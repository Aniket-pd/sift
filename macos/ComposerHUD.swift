import Cocoa
import SwiftUI

// The anchor is in points in AppKit's global, bottom-left coordinate system.
// Manual placement uses window geometry alone. Picker tracking is opt-in.
struct HUDPlacement {
  static let size: CGFloat = 30

  static func screenRect(_ bounds: CGRect, mainHeight: CGFloat) -> CGRect {
    CGRect(x: bounds.minX, y: mainHeight - bounds.maxY, width: bounds.width, height: bounds.height)
  }

  static func initial(_ frame: CGRect) -> CGPoint {
    let sidebar: CGFloat = frame.width >= 970 ? 250 : 0
    let available = frame.width - sidebar
    let right = frame.maxX - max(18, (available - 800) / 2)
    return CGPoint(x: right - min(260, available * 0.51), y: frame.minY + 62)
  }

  static func beside(_ picker: CGRect, in window: CGRect, displays: [CGRect]) -> CGPoint? {
    // visibleFrame can exclude the Dock even when a full-screen window uses
    // that space. Keep the entire ring on the same display as the picker.
    let center = CGPoint(x: picker.midX, y: picker.midY)
    guard let display = displays.first(where: { $0.contains(center) }) else { return nil }
    let area = window.intersection(display)
    guard area.width >= size + 6, area.height >= size + 6 else { return nil }
    let distance = 6 + size / 2
    let safe = area.insetBy(dx: size / 2 + 3, dy: size / 2 + 3)
    for x in [picker.minX - distance, picker.maxX + distance] {
      let point = CGPoint(x: x, y: picker.midY)
      if safe.contains(point) { return point }
    }
    return nil
  }

  static func clamp(_ center: CGPoint, to area: CGRect) -> CGPoint {
    let bounds = area.insetBy(dx: size / 2 + 3, dy: size / 2 + 3)
    return CGPoint(
      x: min(max(center.x, bounds.minX), bounds.maxX).rounded(),
      y: min(max(center.y, bounds.minY), bounds.maxY).rounded())
  }

  static func popup(_ size: CGSize, around anchor: CGRect, screen: CGRect) -> CGRect {
    let safe = screen.insetBy(dx: 9, dy: 9)
    let x = min(max(safe.minX, anchor.midX - size.width / 2), safe.maxX - size.width)
    let top = anchor.maxY + 9
    let bottom = anchor.minY - 9 - size.height
    let fitsAbove = top + size.height <= safe.maxY
    let preferAbove = fitsAbove || (bottom < safe.minY && anchor.midY <= safe.midY)
    let preferred = preferAbove ? top : bottom
    let y = min(max(safe.minY, preferred), safe.maxY - size.height)
    return CGRect(origin: CGPoint(x: x.rounded(), y: y.rounded()), size: size)
  }
}

struct HUDReading {
  let data: [String: Any]
  let project: String
  var pct: Double? { (data["pct"] as? NSNumber)?.doubleValue }
  var level: Int { data["level"] as? Int ?? 0 }
  var active: Bool { data["active"] as? Bool ?? false }
  var reason: String { data["reason"] as? String ?? "missing" }
  var advice: String { data["advice"] as? String ?? "" }
  var state: String {
    switch reason {
    case "missing": return "Waiting"
    case "offline": return "Offline"
    case "context": return "Plan a handoff"
    case "near-limit": return "Context nearly full"
    case "loop": return "Repeated failure"
    case "failed": return "Check failed"
    case "setup": return "Check test setup"
    case "cache": return "Low cache reuse"
    case "reread": return "Repeated reads"
    case "check", "recheck", "unverified": return "Verify changes"
    default: return level > 0 ? "Needs attention" : active ? "On track" : "Idle"
    }
  }
  var accent: NSColor {
    if reason == "offline" || reason == "missing" { return .systemGray }
    return level == 2 ? .systemRed : level == 1 ? .systemOrange : .systemBlue
  }
  var showTip: Bool {
    !advice.isEmpty
      && (level > 0 || ["missing", "offline", "recheck", "unverified"].contains(reason))
  }
  var testValue: String {
    let tested = data["tests"] as? String ?? "Unknown"
    if tested == "Unknown" { return data["progress"] as? String == "Check failed" ? "Failed" : "—" }
    if tested.hasSuffix(" passed") { return String(tested.dropLast(7)) }
    return tested.components(separatedBy: " · ").first ?? tested
  }
  var checkSymbol: String? {
    switch data["progress"] as? String {
    case "Check passed": return "checkmark"
    case "Check failed": return "xmark"
    case "Recheck after edits": return "clock"
    default: return nil
    }
  }
  var task: String {
    guard let type = data["task"] as? String else { return "Unclassified" }
    if data["task_source"] as? String == "manual" { return type.capitalized + " · Manual" }
    return type.capitalized + " · Auto"
      + ((data["task_confidence"] as? String).map { " · " + $0 } ?? "")
  }
  var suggestion: [String: Any]? { data["recommendation"] as? [String: Any] }
  var suggestedSetting: String? {
    guard let rec = suggestion, let setting = rec["setting"] as? String,
      let action = rec["action"] as? String
    else { return nil }
    return action + " · " + setting
  }
  func count(_ key: String) -> String {
    guard let n = data[key] as? Int else { return "—" }
    return n.formatted()
  }
  func percent(_ key: String) -> String {
    guard let n = data[key] as? NSNumber else { return "—" }
    return String(format: "%.1f%%", n.doubleValue)
  }
}

private struct DraftCard: View {
  let draft: DraftPreview
  var body: some View {
    VStack(alignment: .leading, spacing: 5) {
      Label(draft.title, systemImage: "pencil").font(.system(size: 12, weight: .medium))
      if let setting = draft.recommendation.setting {
        Text(setting).font(.system(size: 14, weight: .semibold)).foregroundStyle(.mint)
      }
      Text(draft.recommendation.why).font(.system(size: 12)).foregroundStyle(.white.opacity(0.8))
    }
    .fixedSize(horizontal: false, vertical: true)
    .frame(maxWidth: .infinity, alignment: .leading)
    .padding(10)
    .background(.mint.opacity(0.09), in: RoundedRectangle(cornerRadius: 9))
    .accessibilityElement(children: .combine)
  }
}

private struct PanelBody: View {
  let reading: HUDReading
  let draft: DraftPreview?
  let expanded: Bool
  let toggle: () -> Void
  let report: () -> Void
  let close: () -> Void

  let mint = Color(red: 0.49, green: 0.87, blue: 0.66)
  let muted = Color.white.opacity(0.70)
  var tone: Color {
    reading.level == 2
      ? Color(red: 1, green: 0.57, blue: 0.51)
      : reading.level == 1
        ? Color(red: 1, green: 0.77, blue: 0.40) : reading.pct == nil ? muted : mint
  }
  var accent: Color { reading.level > 0 ? tone : Color(red: 0.51, green: 0.76, blue: 1) }
  func stat(_ label: String, _ value: String, symbol: String? = nil) -> some View {
    VStack(alignment: .leading, spacing: 4) {
      Text(label).foregroundStyle(muted).font(.system(size: 12))
      HStack(spacing: 4) {
        Text(value).lineLimit(1).minimumScaleFactor(0.8)
        if let symbol {
          Image(systemName: symbol).font(.system(size: 11, weight: .bold))
            .foregroundStyle(symbol == "checkmark" ? mint : symbol == "clock" ? .orange : .red)
        }
      }.font(.system(size: 15, weight: .semibold))
    }
  }
  func detail(_ name: String, _ value: String) -> some View {
    HStack(spacing: 8) {
      Text(name).foregroundStyle(muted)
      Spacer(minLength: 0)
      Text(value).lineLimit(1).truncationMode(.middle).help(value)
    }
  }

  var body: some View {
    VStack(alignment: .leading, spacing: 0) {
      VStack(alignment: .leading, spacing: 14) {
        HStack(spacing: 7) {
          Canvas { ctx, _ in
            let c = Color(red: 0.78, green: 0.94, blue: 0.56)
            for (x, y, w) in [(1, 2, 16), (1, 8, 11), (1, 14, 6), (13, 14, 4)] {
              ctx.fill(
                Path(
                  roundedRect: CGRect(x: CGFloat(x), y: CGFloat(y), width: CGFloat(w), height: 2.6),
                  cornerRadius: 1.3), with: .color(x == 1 ? c : .orange))
            }
          }.frame(width: 18, height: 18)
          Text("Sift").font(.system(size: 15, weight: .semibold))
          Spacer(minLength: 1)
          HStack(spacing: 4) {
            Image(
              systemName: reading.level > 0
                ? "exclamationmark.circle"
                : reading.pct == nil ? "circle.dotted" : "checkmark.circle")
            Text(reading.state)
          }.foregroundStyle(tone).font(.system(size: 12, weight: .medium))
          Button(action: close) { Image(systemName: "xmark").frame(width: 18, height: 18) }
            .foregroundStyle(muted).help("Close HUD").accessibilityLabel("Close HUD")
        }
        VStack(spacing: 7) {
          HStack(alignment: .firstTextBaseline) {
            Text("Context used").font(.system(size: 14, weight: .medium))
            Spacer()
            Text(reading.percent("pct")).font(.system(size: 17, weight: .semibold)).foregroundStyle(
              accent)
          }
          GeometryReader { bounds in
            ZStack(alignment: .leading) {
              Capsule().fill(Color.white.opacity(0.16))
              Capsule().fill(Color(nsColor: reading.accent)).frame(
                width: bounds.size.width * min(1, max(0, (reading.pct ?? 0) / 100)))
              ForEach([8, 9], id: \.self) { i in
                Rectangle().fill(.black.opacity(0.4)).frame(width: 1).offset(
                  x: bounds.size.width * CGFloat(i) / 10)
              }
            }
          }.frame(height: 8)
          HStack {
            Text(
              reading.pct == nil
                ? "No context reading"
                : "\(reading.count("input")) of \(reading.count("window")) tokens")
            Spacer()
          }.font(.system(size: 12)).foregroundStyle(muted)
        }
        HStack {
          stat("Cache reuse", reading.percent("cache"))
          Spacer()
          stat("Retries", reading.count("retries"))
          Spacer()
          stat("Tests", reading.testValue, symbol: reading.checkSymbol)
            .help(reading.data["tests"] as? String ?? "No check observed")
        }
        detail("Live task", reading.task).help(reading.data["task_reason"] as? String ?? "")
        if let draft {
          DraftCard(draft: draft)
        } else if let rec = reading.suggestion, let why = rec["why"] as? String {
          VStack(alignment: .leading, spacing: 5) {
            if let setting = reading.suggestedSetting {
              Text(setting).font(.system(size: 13, weight: .semibold)).foregroundStyle(mint)
            }
            Text(why).font(.system(size: 12)).foregroundStyle(muted)
            if let fresh = rec["fresh_start"] as? String {
              Text("New chat · " + fresh).font(.system(size: 12, weight: .medium))
            }
          }.fixedSize(horizontal: false, vertical: true).frame(
            maxWidth: .infinity, alignment: .leading)
        }
        if reading.showTip {
          Text(reading.advice).foregroundStyle(tone).fixedSize(horizontal: false, vertical: true)
        }
        if expanded {
          Divider()
          VStack(spacing: 7) {
            detail("Project", reading.project)
            if let complexity = reading.data["complexity"] as? String {
              detail("Task scope", complexity.capitalized)
            }
            detail("Model", reading.data["model"] as? String ?? "—")
            detail("Effort", reading.data["effort"] as? String ?? "—")
            detail("Fresh input", reading.count("fresh"))
            detail("Output tokens", reading.count("output"))
            detail("Tool calls", reading.count("tools"))
            detail("Repeated reads", reading.count("rereads"))
            detail("Verification", reading.data["progress"] as? String ?? "Unknown")
          }
        }
      }.padding(.horizontal, 17).padding(.vertical, 15)
      Divider()
      HStack(spacing: 12) {
        Button(action: toggle) {
          HStack {
            Text(expanded ? "Hide details" : "Task details")
            Image(systemName: expanded ? "chevron.up" : "chevron.down").font(
              .system(size: 10, weight: .semibold))
          }.frame(height: 36).contentShape(Rectangle())
        }
        Spacer()
        Button(action: report) {
          HStack(spacing: 4) {
            Text("Report")
            Image(systemName: "arrow.up.right").font(.system(size: 10))
          }
          .frame(height: 36).contentShape(Rectangle())
        }.help("Open the full context report")
      }.padding(.horizontal, 17).foregroundStyle(muted)
    }
    .font(.system(size: 13)).monospacedDigit().buttonStyle(.plain)
    .foregroundStyle(.white).frame(width: 312).fixedSize(horizontal: false, vertical: true)
    .background(RoundedRectangle(cornerRadius: 19, style: .continuous).fill(Color(white: 0.133)))
    .overlay(
      RoundedRectangle(cornerRadius: 19, style: .continuous).strokeBorder(Color.white.opacity(0.15))
    )
    .environment(\.colorScheme, .dark)
  }
}

private final class HUDPanel: NSPanel {
  let takesKeys: Bool
  var onClose: (() -> Void)?
  init(interactive: Bool) {
    self.takesKeys = interactive
    super.init(
      contentRect: .zero, styleMask: [.nonactivatingPanel, .borderless], backing: .buffered,
      defer: false)
    isOpaque = false
    backgroundColor = .clear
    isFloatingPanel = true
    isReleasedWhenClosed = false
    hidesOnDeactivate = false
    level = .floating
    hasShadow = interactive
    animationBehavior = .none
    collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .transient, .ignoresCycle]
    appearance = NSAppearance(named: .darkAqua)
    isMovable = false
  }
  override var canBecomeKey: Bool { takesKeys }
  override var canBecomeMain: Bool { false }
  override func cancelOperation(_ sender: Any?) { onClose?() }
  override func keyDown(with event: NSEvent) {
    if event.keyCode == 53 { onClose?() } else { super.keyDown(with: event) }
  }
  override func resignKey() {
    super.resignKey()
    if isVisible { onClose?() }
  }
}

private final class RingView: NSView {
  var hasDraft = false { didSet { needsDisplay = true } }
  var reading = HUDReading(data: [:], project: "") { didSet { needsDisplay = true } }
  var toggle: (() -> Void)?
  var move: ((CGPoint, Bool) -> Void)?
  var start: CGPoint?
  var initial = CGPoint.zero
  var dragging = false
  override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
  override func resetCursorRects() { addCursorRect(bounds, cursor: .pointingHand) }
  override func mouseDown(with event: NSEvent) {
    start = NSEvent.mouseLocation
    initial = CGPoint(x: window?.frame.midX ?? 0, y: window?.frame.midY ?? 0)
    dragging = false
  }
  override func mouseDragged(with event: NSEvent) {
    guard let start else { return }
    let dx = NSEvent.mouseLocation.x - start.x
    let dy = NSEvent.mouseLocation.y - start.y
    if !dragging && hypot(dx, dy) < 3 { return }
    dragging = true
    move?(CGPoint(x: initial.x + dx, y: initial.y + dy), false)
  }
  override func mouseUp(with event: NSEvent) {
    guard start != nil else { return }
    start = nil
    if dragging, let frame = window?.frame {
      move?(CGPoint(x: frame.midX, y: frame.midY), true)
    } else {
      toggle?()
    }
    dragging = false
  }
  override func accessibilityPerformPress() -> Bool {
    toggle?()
    return true
  }
  override func draw(_ dirtyRect: NSRect) {
    let c = CGPoint(x: bounds.midX, y: bounds.midY)
    NSColor(white: 0.16, alpha: 0.97).setFill()
    NSBezierPath(ovalIn: bounds.insetBy(dx: 0.5, dy: 0.5)).fill()
    let outline = NSBezierPath(ovalIn: bounds.insetBy(dx: 4.5, dy: 4.5))
    outline.lineWidth = 2.5
    NSColor(white: 0.38, alpha: 1).setStroke()
    outline.stroke()
    let degree = 360 * min(100, max(0, reading.pct ?? 0)) / 100
    let marker = NSBezierPath()
    marker.appendArc(
      withCenter: c, radius: 10.5, startAngle: 90, endAngle: 90 - degree, clockwise: true)
    marker.lineCapStyle = .round
    marker.lineWidth = 2.5
    reading.accent.setStroke()
    if degree >= 360 { outline.stroke() } else if degree > 0 { marker.stroke() }
    if reading.level > 0 || reading.reason == "offline" {
      let bang = NSBezierPath()
      bang.lineWidth = 2.6
      bang.lineCapStyle = .round
      bang.move(to: CGPoint(x: c.x, y: c.y + 4.7))
      bang.line(to: CGPoint(x: c.x, y: c.y - 0.6))
      bang.stroke()
      reading.accent.setFill()
      NSBezierPath(ovalIn: CGRect(x: c.x - 1.4, y: c.y - 5.7, width: 2.8, height: 2.8)).fill()
    } else if hasDraft {
      NSColor.systemMint.setFill()
      NSBezierPath(ovalIn: bounds.insetBy(dx: 10, dy: 10)).fill()
    } else {
      (reading.pct == nil ? NSColor.gray : NSColor.systemTeal).setFill()
      NSBezierPath(ovalIn: bounds.insetBy(dx: 12, dy: 12)).fill()
    }
  }
}

@MainActor
final class ComposerHUD {
  private let defaults: UserDefaults
  private let board = HUDPanel(interactive: true)
  private let ring = HUDPanel(interactive: false)
  private let control = RingView()
  private var content: NSHostingView<PanelBody>?
  private var reading = HUDReading(data: [:], project: "")
  private var expanded = false
  private var popupAnchor: CGRect?
  private var area: CGRect?
  private var target: CGRect?
  private var hostID: CGWindowID?
  private var timer: Timer?
  private var monitor: Any?
  private var inMenuMode = false
  private var offset: CGPoint
  private var hiding = false
  private var testing = false
  private var picker = ModelPicker()
  private var lookup: Task<Void, Never>?
  private var lookupWindow: PickerWindow?
  private var nextLookup: TimeInterval = 0
  private var pickerRect: CGRect?
  private var pointAfter: TimeInterval?
  private var draftGate = DraftGate()
  private var previewTask: Task<Void, Never>?
  private var draft: DraftPreview? {
    didSet {
      guard oldValue != draft else { return }
      control.hasDraft = draft != nil
      refreshRingLabel()
      if board.isVisible { renderPanel() }
      onDraftChange?(draft)
    }
  }
  var onDraftChange: ((DraftPreview?) -> Void)?
  var previewsDrafts: Bool { defaults.bool(forKey: "previewDrafts") }

  func setDraftPreview(_ enabled: Bool) {
    defaults.set(enabled, forKey: "previewDrafts")
    if !enabled { sampleDraft(nil) }
  }

  private func sampleDraft(_ text: String?) {
    let previous = draftGate.fingerprint
    let ready = draftGate.ready(text)
    if draftGate.fingerprint != previous {
      previewTask?.cancel()
      previewTask = nil
      draft = nil
    }
    guard ready, let text else { return }
    previewTask = Task { [weak self] in
      let result = await DraftPreview.evaluate(text)
      guard let self, !Task.isCancelled, self.previewsDrafts, self.alignment == "Aligned",
        NSWorkspace.shared.frontmostApplication?.processIdentifier == self.lookupWindow?.pid
      else { return }
      self.draft = result
    }
  }
  var onAlignmentChange: (() -> Void)?
  var onPointResult: ((Bool) -> Void)?
  private(set) var alignment = "Waiting" {
    didSet {
      if oldValue != alignment {
        refreshRingLabel()
        onAlignmentChange?()
      }
    }
  }
  var following: Bool { defaults.bool(forKey: "followModelPicker") }
  var openReport: (() -> Void)?
  var enabled: Bool { !defaults.bool(forKey: "composerRingHidden") }

  init(defaults: UserDefaults = .standard) {
    self.defaults = defaults
    offset = CGPoint(
      x: defaults.double(forKey: "composerX"), y: defaults.double(forKey: "composerY"))
    ring.setContentSize(CGSize(width: HUDPlacement.size, height: HUDPlacement.size))
    ring.contentView = control
    control.setAccessibilityElement(true)
    control.setAccessibilityRole(.button)
    control.toggle = { [weak self] in self?.togglePanel() }
    control.move = { [weak self] point, commit in self?.place(point, commit: commit) }
    board.onClose = { [weak self] in self?.close() }
  }

  func start() {
    guard timer == nil else { return }
    let t = Timer(timeInterval: 0.32, repeats: true) { [weak self] _ in
      MainActor.assumeIsolated { self?.followWindow() }
    }
    t.tolerance = 0.06
    RunLoop.main.add(t, forMode: .common)
    timer = t
    NSWorkspace.shared.notificationCenter.addObserver(
      self, selector: #selector(frontChanged), name: NSWorkspace.didActivateApplicationNotification,
      object: nil)
    followWindow()
  }
  func stop() {
    timer?.invalidate()
    timer = nil
    NSWorkspace.shared.notificationCenter.removeObserver(self)
    hide()
  }
  @objc private func frontChanged(_ n: Notification) { followWindow() }
  func setEnabled(_ enabled: Bool) {
    defaults.set(!enabled, forKey: "composerRingHidden")
    if !enabled { hide() } else { followWindow() }
  }
  func reset() {
    setFollowing(false)
    offset = .zero
    defaults.removeObject(forKey: "composerX")
    defaults.removeObject(forKey: "composerY")
    setEnabled(true)
  }

  func setFollowing(_ follow: Bool) {
    defaults.set(follow, forKey: "followModelPicker")
    clearPicker()
    refreshRingLabel()
    onAlignmentChange?()
    if follow {
      setEnabled(true)
    } else if !testing && !control.dragging {
      followWindow()
    }
  }

  func pointAtPicker() {
    close()
    clearPicker()
    pointAfter = ProcessInfo.processInfo.systemUptime + 4
    alignment = "Point now"
    ring.orderOut(nil)
  }

  private func clearPicker() {
    sampleDraft(nil)
    lookup?.cancel()
    lookup = nil
    if lookupWindow != nil { picker = ModelPicker() }
    lookupWindow = nil
    pickerRect = nil
    pointAfter = nil
    nextLookup = 0
    alignment = "Waiting"
  }

  private func track(_ window: PickerWindow, mainHeight: CGFloat, visible: CGRect) {
    guard AXIsProcessTrusted() else {
      if lookupWindow != nil { clearPicker() }
      alignment = "Needs access"
      return
    }
    let now = ProcessInfo.processInfo.systemUptime
    if lookupWindow != window {
      sampleDraft(nil)
      lookup?.cancel()
      lookup = nil
      if let old = lookupWindow, old.pid == window.pid, old.id == window.id,
        old.bounds.size == window.bounds.size
      {
        pickerRect = pickerRect?.offsetBy(
          dx: window.bounds.minX - old.bounds.minX,
          dy: old.bounds.minY - window.bounds.minY)
      } else {
        pickerRect = nil
      }
      lookupWindow = window
      nextLookup = 0
      alignment = "Searching"
    }
    guard lookup == nil, now >= nextLookup else { return }
    let point: CGPoint?
    if pointAfter != nil {
      let location = NSEvent.mouseLocation
      point = CGPoint(x: location.x, y: mainHeight - location.y)
      pointAfter = nil
    } else {
      point = nil
    }
    lookup = Task { [weak self, picker] in
      let match = await picker.locate(in: window, pointingAt: point)
      guard let self, !Task.isCancelled, self.lookupWindow == window else { return }
      defer { if !Task.isCancelled { self.lookup = nil } }
      guard self.enabled, self.following, !self.control.dragging, !self.inMenuMode,
        NSWorkspace.shared.frontmostApplication?.processIdentifier == window.pid
      else { return }
      self.pickerRect = match.map { HUDPlacement.screenRect($0, mainHeight: mainHeight) }
      self.nextLookup = match == nil ? ProcessInfo.processInfo.systemUptime + 1.3 : 0
      self.attach(
        window.id, frame: HUDPlacement.screenRect(window.bounds, mainHeight: mainHeight),
        visible: visible)
      if point != nil { self.onPointResult?(self.alignment == "Aligned") }
      if self.previewsDrafts, self.alignment == "Aligned", let match {
        let sample = await picker.focusedDraft(in: window, near: match)
        guard !Task.isCancelled, self.previewsDrafts, self.lookupWindow == window,
          NSWorkspace.shared.frontmostApplication?.processIdentifier == window.pid
        else { return }
        self.sampleDraft(sample)
      } else {
        self.sampleDraft(nil)
      }
    }
  }
  func update(_ metrics: [String: Any], project: String) {
    reading = HUDReading(data: metrics, project: project)
    control.reading = reading
    refreshRingLabel()
    if board.isVisible { renderPanel() }
  }
  private func refreshRingLabel() {
    let label =
      "Sift · \(reading.project) · \(reading.percent("pct")) context · \(reading.state) · Picker \(following ? alignment : "Manual")"
    var spacing = ""
    if alignment == "Aligned", let rect = pickerRect {
      let actual = ring.frame
      let gap = max(rect.minX - actual.maxX, actual.minX - rect.maxX)
      let delta = abs(rect.midY - actual.midY)
      spacing = String(format: "\nPicker gap %.1f pt · Center offset %.1f pt", gap, delta)
    }
    let suggestion: String
    if let draft {
      let setting = draft.recommendation.setting ?? draft.recommendation.why
      suggestion = "\n\(draft.title) · \(setting)"
    } else {
      suggestion = reading.suggestedSetting.map { "\nNext request · " + $0 } ?? ""
    }
    control.toolTip = label + suggestion + spacing + "\nClick for details or drag to reposition."
    control.setAccessibilityLabel(label + suggestion)
  }
  func unavailable(_ message: String) {
    update(["reason": "offline", "advice": message], project: reading.project)
  }

  private func followWindow() {
    guard !inMenuMode, !control.dragging else { return }
    if let pointAfter, ProcessInfo.processInfo.systemUptime < pointAfter { return }
    guard enabled, let front = NSWorkspace.shared.frontmostApplication,
      front.bundleIdentifier == "com.openai.codex", !front.isHidden,
      let first = NSScreen.screens.first,
      let windows = CGWindowListCopyWindowInfo(
        [.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]]
    else {
      hide()
      return
    }
    for window in windows {
      guard window[kCGWindowOwnerPID as String] as? Int32 == front.processIdentifier,
        window[kCGWindowLayer as String] as? Int == 0,
        let id = window[kCGWindowNumber as String] as? CGWindowID,
        let raw = window[kCGWindowBounds as String] as? NSDictionary,
        let quartz = CGRect(dictionaryRepresentation: raw), quartz.width >= 380,
        quartz.height >= 260
      else { continue }
      let frame = HUDPlacement.screenRect(quartz, mainHeight: first.frame.height)
      let visible = NSScreen.screens.map { $0.visibleFrame.intersection(frame) }.filter {
        !$0.isNull
      }
      guard let screen = visible.max(by: { $0.width * $0.height < $1.width * $1.height }),
        screen.width >= 100, screen.height >= 100
      else { continue }
      if following {
        track(
          PickerWindow(pid: front.processIdentifier, id: id, bounds: quartz),
          mainHeight: first.frame.height, visible: screen)
      }
      attach(id, frame: frame, visible: screen)
      return
    }
    hide()
  }

  private func attach(_ id: CGWindowID, frame: CGRect, visible: CGRect) {
    if hostID != id { close() }
    let changed = target != frame || area != visible
    hostID = id
    target = frame
    area = visible
    let base = HUDPlacement.initial(frame)
    let aligned = pickerRect.flatMap {
      HUDPlacement.beside(
        $0, in: frame, displays: testing ? [frame] : NSScreen.screens.map { $0.frame })
    }
    if following && lookupWindow != nil {
      alignment = aligned != nil ? "Aligned" : (pickerRect == nil ? "Searching" : "No room")
    }
    if pickerRect != nil && aligned == nil {
      if board.isVisible { close() }
      if ring.isVisible { ring.orderOut(nil) }
      return
    }
    let p =
      aligned
      ?? HUDPlacement.clamp(
        CGPoint(x: base.x + offset.x, y: base.y + offset.y), to: visible)
    let moved = moveRing(p)
    if moved { refreshRingLabel() }
    if !testing && !ring.isVisible { ring.orderFrontRegardless() }
    if board.isVisible && (moved || changed) {
      popupAnchor = ring.frame
      renderPanel()
    }
  }
  private func hide() {
    if pointAfter != nil { onPointResult?(false) }
    if lookupWindow != nil || pointAfter != nil || alignment != "Waiting" { clearPicker() }
    if !inMenuMode && board.isVisible { close() }
    if ring.isVisible { ring.orderOut(nil) }
    hostID = nil
    area = nil
    target = nil
  }
  @discardableResult private func moveRing(_ center: CGPoint) -> Bool {
    let origin = CGPoint(x: center.x - HUDPlacement.size / 2, y: center.y - HUDPlacement.size / 2)
    guard ring.frame.origin != origin else { return false }
    ring.setFrameOrigin(origin)
    return true
  }
  private func place(_ point: CGPoint, commit: Bool) {
    guard let target, let area else { return }
    if board.isVisible { close() }
    let p = HUDPlacement.clamp(point, to: area)
    moveRing(p)
    if commit {
      if following { setFollowing(false) }
      let base = HUDPlacement.initial(target)
      offset = CGPoint(x: p.x - base.x, y: p.y - base.y)
      defaults.set(offset.x, forKey: "composerX")
      defaults.set(offset.y, forKey: "composerY")
    }
  }

  func openFromMenu(_ button: NSStatusBarButton?) {
    if board.isVisible {
      close()
      return
    }
    followWindow()
    if ring.isVisible {
      togglePanel()
      return
    }
    guard let screen = button?.window?.screen ?? NSScreen.main else { return }
    inMenuMode = true
    popupAnchor =
      button?.window?.frame
      ?? CGRect(x: screen.visibleFrame.maxX - 180, y: screen.visibleFrame.maxY, width: 1, height: 1)
    show()
  }
  private func togglePanel() {
    if board.isVisible {
      close()
      return
    }
    guard ring.isVisible else { return }
    popupAnchor = ring.frame
    show()
  }
  private func show() {
    expanded = false
    renderPanel()
    board.makeKeyAndOrderFront(nil)
    // Only observe the fact of an outside click while the panel is open.
    monitor = NSEvent.addGlobalMonitorForEvents(matching: [
      .leftMouseDown, .rightMouseDown, .otherMouseDown,
    ]) { [weak self] _ in
      self?.close()
    }
  }
  func close() {
    guard !hiding else { return }
    hiding = true
    if let monitor {
      NSEvent.removeMonitor(monitor)
      self.monitor = nil
    }
    inMenuMode = false
    popupAnchor = nil
    if board.isVisible { board.orderOut(nil) }
    hiding = false
  }
  private func toggleDetails() {
    expanded.toggle()
    renderPanel()
  }
  private func renderPanel() {
    guard let anchor = popupAnchor else { return }
    let view = PanelBody(
      reading: reading, draft: draft, expanded: expanded,
      toggle: { [weak self] in self?.toggleDetails() },
      report: { [weak self] in
        self?.close()
        self?.openReport?()
      }, close: { [weak self] in self?.close() })
    let host: NSHostingView<PanelBody>
    if let content {
      host = content
      host.rootView = view
    } else {
      host = NSHostingView(rootView: view)
      host.sizingOptions = [.intrinsicContentSize]
      content = host
      board.contentView = host
    }
    let display =
      NSScreen.screens.first { $0.frame.contains(CGPoint(x: anchor.midX, y: anchor.midY)) }
      ?? NSScreen.main
    guard let display else { return }
    let size = host.intrinsicContentSize
    let frame = HUDPlacement.popup(size, around: anchor, screen: display.visibleFrame)
    if frame != board.frame { board.setFrame(frame, display: true) }
    host.layoutSubtreeIfNeeded()
    board.invalidateShadow()
  }
}

// Use synthetic inputs and render only Sift's own offscreen views.
extension ComposerHUD {
  private static func checkAlignment(_ hud: ComposerHUD, in frame: CGRect) {
    let quartz = HUDPlacement.screenRect(frame, mainHeight: 1080)
    let host = PickerWindow(pid: 1, id: 1, bounds: quartz)
    precondition(host.matches(quartz))
    precondition(!host.matches(quartz.offsetBy(dx: 100, dy: 0)))
    precondition(!host.plausible(CGRect(x: quartz.midX, y: quartz.minY, width: 150, height: 30)))
    precondition(!host.plausible(quartz))
    let scores = [
      "GPT-6.3 Astra High", "Choose model", "Send", "Open model settings", "Model settings",
    ]
    .map { PickerMatch.score(identifier: "", labels: [$0]) }
    precondition(scores == [3, 2, 0, 0, 0])
    precondition(PickerMatch.best(scores) == 0)
    precondition(PickerMatch.best([3, 3]) == nil && PickerMatch.best([0]) == nil)
    precondition(PickerMatch.score(identifier: "composer.model-picker", labels: []) == 4)
    hud.defaults.set(true, forKey: "followModelPicker")
    hud.lookupWindow = host
    for x in [frame.maxX - 265, frame.midX, frame.midX - 80, frame.minX + 10] {
      let button = CGRect(x: x, y: quartz.maxY - 76, width: 150, height: 30)
      let editor = CGRect(
        x: quartz.minX + 4, y: button.minY - 55, width: quartz.width - 8, height: 42)
      precondition(host.acceptsEditor(editor, near: button, role: "AXTextArea", subrole: ""))
      precondition(!host.acceptsEditor(editor, near: button, role: "AXTextField", subrole: ""))
      precondition(
        !host.acceptsEditor(editor, near: button, role: "AXTextArea", subrole: "AXSecureTextField"))
      precondition(
        !host.acceptsEditor(
          editor.offsetBy(dx: 0, dy: -200), near: button, role: "AXTextArea", subrole: ""))
      precondition(host.plausible(button))
      precondition((0..<9).flatMap { host.sampleRow($0) }.contains { button.contains($0) })
      let screenButton = HUDPlacement.screenRect(button, mainHeight: 1080)
      hud.pickerRect = screenButton
      hud.attach(host.id, frame: frame, visible: frame)
      let ring = hud.ring.frame
      precondition(hud.alignment == "Aligned" && frame.contains(ring))
      precondition(hud.control.toolTip?.contains("Picker Aligned") == true)
      precondition(ring.midY == screenButton.midY && !ring.intersects(screenButton))
      if x == frame.minX + 10 {
        precondition(ring.minX - screenButton.maxX == 6)
      } else {
        precondition(screenButton.minX - ring.maxX == 6)
      }
    }
    hud.pickerRect = nil
    hud.attach(host.id, frame: frame, visible: frame)
    precondition(hud.alignment == "Searching")
    hud.place(HUDPlacement.initial(frame), commit: true)
    precondition(!hud.following && hud.lookupWindow == nil)
    print("Picker labels, ambiguous matches, side panel, edge switching and manual fallback OK")
  }

  static func selfCheck() {
    let suite = "local.codexsift.test.\(UUID().uuidString)"
    let prefs = UserDefaults(suiteName: suite)!
    defer { prefs.removePersistentDomain(forName: suite) }
    let hud = ComposerHUD(defaults: prefs)
    hud.testing = true
    let frame = CGRect(x: 45, y: 80, width: 1020, height: 620)
    let second = CGRect(x: -1440, y: 0, width: 1440, height: 900)
    precondition(
      HUDPlacement.screenRect(CGRect(x: -1440, y: 180, width: 1440, height: 900), mainHeight: 1080)
        == second)
    for display in [frame, second] {
      for start in [
        display.origin, CGPoint(x: display.maxX, y: display.maxY),
        CGPoint(x: display.midX, y: display.midY),
      ] {
        let p = HUDPlacement.clamp(start, to: display)
        let pop = HUDPlacement.popup(
          CGSize(width: 312, height: 338), around: CGRect(origin: p, size: .zero), screen: display)
        precondition(display.contains(pop))
      }
    }
    let full = CGRect(x: 0, y: 0, width: 1400, height: 900)
    let reserved = CGRect(x: 0, y: 78, width: 1400, height: 822)
    let pill = CGRect(x: 740, y: 46, width: 173, height: 31)
    let expected = CGPoint(x: 719, y: 61.5)
    precondition(HUDPlacement.beside(pill, in: full, displays: [reserved]) == nil)
    precondition(HUDPlacement.beside(pill, in: full, displays: [second, full]) == expected)
    precondition(HUDPlacement.beside(pill, in: reserved, displays: [full]) == nil)
    checkAlignment(hud, in: frame)
    checkAlignment(hud, in: second)
    hud.attach(1, frame: frame, visible: frame)
    let origin = hud.ring.frame.origin
    hud.place(CGPoint(x: origin.x + 40, y: origin.y + 48), commit: true)
    let saved = ComposerHUD(defaults: prefs)
    precondition(saved.offset == hud.offset)
    let moved = frame.offsetBy(dx: 120, dy: 40)
    hud.attach(1, frame: moved, visible: moved)
    precondition(hud.ring.frame.origin == CGPoint(x: origin.x + 145, y: origin.y + 73))
    let m: [String: Any] = [
      "pct": 31.0, "input": 79433, "window": 258400, "cache": 98.3, "active": true, "level": 0,
      "reason": "ok", "tests": "29/29 passed", "progress": "Check passed", "retries": 0,
      "tools": 13, "fresh": 14211, "rereads": 0, "output": 901, "task": "feature",
      "task_confidence": "high", "model": "Example", "effort": "high",
      "recommendation": [
        "setting": "Example · Medium", "action": "Adjust effort",
        "why": "Use moderate reasoning for implementation and checks.",
      ],
    ]
    hud.update(m, project: "example")
    hud.popupAnchor = hud.ring.frame
    hud.renderPanel()
    precondition(hud.reading.testValue == "29/29")
    precondition(hud.control.toolTip?.contains("Adjust effort · Example · Medium") == true)
    let small = hud.board.frame.size
    print("HUD size", small)
    precondition(small.width == 312 && small.height > 190, "size \(small)")
    hud.snapshot("normal")
    precondition(!hud.previewsDrafts)
    var gate = DraftGate()
    precondition(!gate.ready("a") && !gate.ready("a") && gate.ready("a"))
    precondition(!gate.ready("a") && !gate.ready("b") && !gate.ready(nil))
    hud.setDraftPreview(true)
    hud.sampleDraft("example")
    hud.draft = DraftPreview(
      task: "docs", complexity: "light",
      recommendation: .init(
        setting: "Example · Low", why: "A small wording change usually needs little reasoning."))
    hud.renderPanel()
    precondition(hud.control.toolTip?.contains("Draft · Docs · Light") == true)
    precondition(hud.reading.suggestedSetting == "Adjust effort · Example · Medium")
    hud.snapshot("draft")
    hud.setDraftPreview(false)
    precondition(hud.draft == nil && !hud.control.hasDraft)
    hud.renderPanel()
    hud.toggleDetails()
    precondition(hud.board.frame.height > small.height)
    hud.snapshot("expanded")
    var warning = m
    warning["pct"] = 92.0
    warning["input"] = 237728
    warning["level"] = 2
    warning["reason"] = "near-limit"
    warning["advice"] = "Context reached 90%. Save a short handoff before the next major change."
    hud.update(warning, project: "example")
    hud.toggleDetails()
    precondition(hud.reading.showTip && hud.board.frame.height > small.height)
    hud.snapshot("warning")
    hud.unavailable("Offline")
    precondition(hud.reading.pct == nil)
    hud.close()
    hud.setEnabled(false)
    precondition(!hud.enabled && hud.target == nil && hud.popupAnchor == nil)
    print("HUD placement, drag, live metrics, details, alerts and offline state OK")
  }

  private func snapshot(_ name: String) {
    guard let path = ProcessInfo.processInfo.environment["SIFT_TEST_RENDER"], let content else {
      return
    }
    for (label, view) in [("panel", content as NSView), ("ring", control as NSView)] {
      guard let rep = view.bitmapImageRepForCachingDisplay(in: view.bounds) else { continue }
      view.cacheDisplay(in: view.bounds, to: rep)
      let file = URL(fileURLWithPath: path).appendingPathComponent("\(name)-\(label).png")
      try? rep.representation(using: .png, properties: [:])?.write(to: file)
    }
  }
}
