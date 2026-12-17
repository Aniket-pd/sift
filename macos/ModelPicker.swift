import ApplicationServices
import Foundation

// Accessibility and CGWindow use the same top-left, global coordinate system.
struct PickerWindow: Equatable, Sendable {
  let pid: pid_t
  let id: CGWindowID
  let bounds: CGRect

  func matches(_ rect: CGRect) -> Bool {
    abs(bounds.minX - rect.minX) <= 8 && abs(bounds.minY - rect.minY) <= 8
      && abs(bounds.width - rect.width) <= 12 && abs(bounds.height - rect.height) <= 12
  }

  // The app can switch focus to a different window between locating the
  // model picker and sampling the editor, even with identical window frames.
  func ownsDraft(_ frame: CGRect, root: CFTypeRef, picker: CFTypeRef, editor: CFTypeRef) -> Bool {
    matches(frame) && CFEqual(root, picker) && CFEqual(root, editor)
  }

  var strip: CGRect {
    let h = min(188, bounds.height * 0.45)
    return CGRect(x: bounds.minX, y: bounds.maxY - h, width: bounds.width, height: h)
  }

  func plausible(_ rect: CGRect) -> Bool {
    (20...420).contains(rect.width) && (14...64).contains(rect.height)
      && strip.contains(CGPoint(x: rect.midX, y: rect.midY))
      && bounds.insetBy(dx: -2, dy: -2).contains(rect)
  }

  func acceptsEditor(_ rect: CGRect, near button: CGRect, role: String, subrole: String) -> Bool {
    role == "AXTextArea" && (subrole.isEmpty || subrole == "AXUnknown")
      && plausible(button) && bounds.insetBy(dx: -2, dy: -2).contains(rect)
      && rect.width >= 180 && rect.height >= 14 && rect.height <= bounds.height * 0.65
      && rect.minY < button.minY && (-12...96).contains(button.minY - rect.maxY)
      && rect.insetBy(dx: -36, dy: 0).minX <= button.midX && rect.maxX + 36 >= button.midX
  }

  // Sample the composer row in small batches. A 90-point model label
  // and 24-point button height are enough for adjacent samples to hit it.
  func sampleRow(_ index: Int) -> [CGPoint] {
    let rows: [CGFloat] = [60, 40, 80, 20, 100, 120, 140, 160, 180]
    let y = bounds.maxY - rows[index % rows.count]
    guard y >= strip.minY else { return [] }
    return stride(from: bounds.maxX - 42, through: bounds.minX, by: -84)
      .prefix(64).map { CGPoint(x: $0, y: y) }
  }
}

// Only inspect labels on button-sized controls in the lower part of the window.
// Prefer stable identifiers. If two controls tie, ask the user to point to one.
enum PickerMatch {
  static func score(identifier: String, labels: [String]) -> Int {
    let id = identifier.lowercased().filter { $0.isLetter || $0.isNumber }
    if [
      "modelpicker", "modelselector", "modelmenu", "modeldropdown", "modelbutton",
      "modelandreasoning", "modelandintelligence", "switchmodel", "selectmodel",
    ].contains(
      where: { id.contains($0) })
    {
      return 4
    }
    var score = 0
    for label in labels where label.count <= 100 {
      let text = label.lowercased().trimmingCharacters(in: .whitespacesAndNewlines)
      if text.range(
        of: #"^(?:(?:model|using|current model)[: ]+)?(?:gpt[\s‐‑–-]?\d+(?:\.\d+)?|o[134])\b"#,
        options: .regularExpression) != nil
      {
        score = max(score, 3)
      } else if text.range(
        of:
          #"^(?:(?:select|choose|switch|change|current) (?:a )?)?model(?: picker| selector| menu| and (?:reasoning|effort|intelligence)|,|:|$)"#,
        options: .regularExpression) != nil
      {
        score = max(score, 2)
      }
    }
    return score
  }

  static func best(_ scores: [Int]) -> Int? {
    guard let highest = scores.max(), highest > 0,
      let first = scores.firstIndex(of: highest), first == scores.lastIndex(of: highest)
    else { return nil }
    return first
  }
}

private enum AXRead {
  static func value(_ element: AXUIElement, _ key: String) -> CFTypeRef? {
    var result: CFTypeRef?
    guard AXUIElementCopyAttributeValue(element, key as CFString, &result) == .success
    else { return nil }
    return result
  }

  static func element(_ source: AXUIElement, _ key: String) -> AXUIElement? {
    guard let ref = value(source, key), CFGetTypeID(ref) == AXUIElementGetTypeID() else {
      return nil
    }
    return (ref as! AXUIElement)
  }

  static func rect(_ position: CFTypeRef?, _ size: CFTypeRef?) -> CGRect? {
    guard let position, let size, CFGetTypeID(position) == AXValueGetTypeID(),
      CFGetTypeID(size) == AXValueGetTypeID()
    else { return nil }
    var p = CGPoint.zero
    var s = CGSize.zero
    guard AXValueGetValue(position as! AXValue, .cgPoint, &p),
      AXValueGetValue(size as! AXValue, .cgSize, &s), s.width > 0, s.height > 0
    else { return nil }
    return CGRect(origin: p, size: s)
  }

  static func frame(_ e: AXUIElement) -> CGRect? {
    rect(value(e, kAXPositionAttribute), value(e, kAXSizeAttribute))
  }

  static func attributes(_ e: AXUIElement, _ keys: [String]) -> [AnyObject]? {
    var result: CFArray?
    guard AXUIElementCopyMultipleAttributeValues(e, keys as CFArray, [], &result) == .success,
      let values = result as? [AnyObject], values.count == keys.count
    else { return nil }
    return values
  }

  static func children(_ e: AXUIElement) -> [AXUIElement] {
    var count = 0
    var result: CFArray?
    let key = kAXChildrenAttribute as CFString
    guard AXUIElementGetAttributeValueCount(e, key, &count) == .success, count > 0,
      AXUIElementCopyAttributeValues(e, key, max(0, count - 48), min(48, count), &result)
        == .success,
      let result
    else { return [] }
    return result as! [AXUIElement]
  }
}

// Runs on a separate executor so a busy app can't stall the Sift menu.
// All retained AX references are discarded when the user changes windows.
actor ModelPicker {
  private var app: AXUIElement?
  private var windowID: CGWindowID?
  private var pid: pid_t?
  private var selected: AXUIElement?
  private var row = 0
  private static let buttons = [
    "AXButton", "AXPopUpButton", "AXMenuButton", "AXRadioButton",
    "AXDisclosureTriangle",
  ]
  private static let leaves = [
    "AXStaticText", "AXTextArea", "AXTextField", "AXImage", "AXLink",
    "AXTable", "AXOutline", "AXMenu", "AXMenuItem", "AXScrollBar",
  ]

  // Some SwiftUI controls expose a pressable group instead of AXButton.
  // Read the advertised actions only. Never perform one.
  private func isButton(_ element: AXUIElement, role: String) -> Bool {
    if Self.buttons.contains(role) { return true }
    guard role == "AXGroup" else { return false }
    var actions: CFArray?
    guard AXUIElementCopyActionNames(element, &actions) == .success,
      let names = actions as? [String]
    else { return false }
    return names.contains(kAXPressAction)
  }

  func locate(in window: PickerWindow, pointingAt point: CGPoint?) -> CGRect? {
    guard AXIsProcessTrusted(), !Task.isCancelled else { return nil }
    if windowID != window.id || pid != window.pid {
      windowID = window.id
      pid = window.pid
      app = AXUIElementCreateApplication(window.pid)
      selected = nil
      row = 0
    }
    guard let app else { return nil }
    AXUIElementSetMessagingTimeout(app, 0.08)
    guard
      let root = AXRead.element(app, kAXFocusedWindowAttribute)
        ?? AXRead.element(app, kAXMainWindowAttribute),
      let rect = AXRead.frame(root), window.matches(rect)
    else { return nil }

    if let point {
      guard window.strip.contains(point), let hit = hitButton(app, point, window),
        let frame = AXRead.frame(hit), frame.contains(point)
      else { return nil }
      selected = hit
      return frame
    }
    if let selected, let frame = AXRead.frame(selected), window.plausible(frame),
      let visible = hitButton(app, CGPoint(x: frame.midX, y: frame.midY), window),
      CFEqual(visible, selected)
    {
      return frame
    }
    selected = nil
    if let found = findButton(root, app, window) { return found }
    // Virtualized toolbars can be missing from AXChildren. Ask the app
    // which control is at each position, without moving the pointer.
    for _ in 0..<3 {
      let points = window.sampleRow(row)
      row = (row + 1) % 9
      var matches: [(AXUIElement, CGRect, Int)] = []
      for p in points {
        guard !Task.isCancelled else { return nil }
        guard let button = hitButton(app, p, window), let frame = AXRead.frame(button),
          frame.contains(p), !matches.contains(where: { $0.1 == frame })
        else { continue }
        let score = scoreButton(button)
        if score > 0 { matches.append((button, frame, score)) }
      }
      if let i = PickerMatch.best(matches.map { $0.2 }) {
        selected = matches[i].0
        return matches[i].1
      }
    }
    return nil
  }

  // Only called after separate draft opt-in. Don't read values while locating a picker.
  func focusedDraft(in window: PickerWindow, near button: CGRect) -> String? {
    guard !Task.isCancelled, AXIsProcessTrusted(), window.id == windowID, pid == window.pid,
      let app, let selected, scoreButton(selected) > 0,
      let root = AXRead.element(app, kAXFocusedWindowAttribute),
      let bounds = AXRead.frame(root),
      let pickerWindow = AXRead.element(selected, kAXWindowAttribute),
      let editor = AXRead.element(app, kAXFocusedUIElementAttribute),
      let parent = AXRead.element(editor, kAXWindowAttribute),
      window.ownsDraft(bounds, root: root, picker: pickerWindow, editor: parent),
      let frame = AXRead.frame(editor),
      let role = AXRead.value(editor, kAXRoleAttribute) as? String,
      window.acceptsEditor(
        frame, near: button, role: role,
        subrole: AXRead.value(editor, kAXSubroleAttribute) as? String ?? ""),
      !Task.isCancelled, let value = AXRead.value(editor, kAXValueAttribute) as? String,
      !value.isEmpty, value.utf8.count <= 8192
    else { return nil }
    return value
  }

  private func scoreButton(_ node: AXUIElement) -> Int {
    let keys = [
      kAXIdentifierAttribute, kAXTitleAttribute, kAXDescriptionAttribute, kAXHelpAttribute,
    ]
    let data = AXRead.attributes(node, keys)
    func string(_ i: Int) -> String {
      if let data { return data[i] as? String ?? "" }
      return AXRead.value(node, keys[i]) as? String ?? ""
    }
    var labels = [string(1), string(2), string(3)]
    if let role = AXRead.value(node, kAXRoleAttribute) as? String,
      ["AXButton", "AXPopUpButton", "AXMenuButton"].contains(role),
      let value = AXRead.value(node, kAXValueAttribute) as? String
    {
      labels.append(value)
    }
    let direct = PickerMatch.score(identifier: string(0), labels: labels)
    if direct > 0 { return direct }
    // A composite control may put its model and effort in separate labels.
    for child in AXRead.children(node).prefix(6) {
      guard AXRead.value(child, kAXRoleAttribute) as? String == "AXStaticText",
        let label = AXRead.value(child, kAXValueAttribute) as? String
      else { continue }
      if PickerMatch.score(identifier: "", labels: [label]) == 3 { return 3 }
    }
    return 0
  }

  private func hitButton(_ app: AXUIElement, _ point: CGPoint, _ window: PickerWindow)
    -> AXUIElement?
  {
    var hit: AXUIElement?
    guard AXUIElementCopyElementAtPosition(app, Float(point.x), Float(point.y), &hit) == .success
    else { return nil }
    for _ in 0..<6 {
      guard let node = hit, let role = AXRead.value(node, kAXRoleAttribute) as? String else {
        break
      }
      if let frame = AXRead.frame(node), window.plausible(frame), isButton(node, role: role) {
        return node
      }
      if ["AXWindow", "AXApplication", "AXTextArea", "AXTextField"].contains(role) { break }
      hit = AXRead.element(node, kAXParentAttribute)
    }
    return nil
  }

  private func findButton(_ root: AXUIElement, _ app: AXUIElement, _ window: PickerWindow)
    -> CGRect?
  {
    // Visit the trailing composer branch before the many siblings in the
    // transcript. Keep a deadline and node budget even on very long threads.
    var nodes = [root]
    var matches: [(AXUIElement, CGRect, Int)] = []
    var i = 0
    let deadline = ProcessInfo.processInfo.systemUptime + 0.20
    while !nodes.isEmpty && i < 550 && !Task.isCancelled
      && ProcessInfo.processInfo.systemUptime < deadline
    {
      let node = nodes.removeLast()
      i += 1
      guard
        let meta = AXRead.attributes(
          node, [kAXRoleAttribute, kAXPositionAttribute, kAXSizeAttribute]),
        let role = meta[0] as? String, !Self.leaves.contains(role)
      else { continue }
      let frame = AXRead.rect(meta[1], meta[2])
      if let frame, !window.strip.intersects(frame) { continue }
      if let frame, window.plausible(frame), isButton(node, role: role) {
        let score = scoreButton(node)
        if score > 0 { matches.append((node, frame, score)) }
      } else if nodes.count < 480 {
        nodes.append(contentsOf: AXRead.children(node))
      }
    }
    guard !Task.isCancelled, let index = PickerMatch.best(matches.map { $0.2 }) else { return nil }
    let (candidate, frame, _) = matches[index]
    guard let hit = hitButton(app, CGPoint(x: frame.midX, y: frame.midY), window),
      CFEqual(candidate, hit)
    else { return nil }
    selected = candidate
    return frame
  }
}
