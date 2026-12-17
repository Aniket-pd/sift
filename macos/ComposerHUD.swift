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

  static func pinnedAnchor(_ button: CGRect, in window: CGRect) -> CGRect {
    // Leave room for the composer above its controls without reading the editor.
    guard button.minY - window.minY < 188 else { return button }
    var reserved = button
    reserved.size.height += 88
    return reserved
  }

  static func availableHeight(around anchor: CGRect, screen: CGRect) -> CGFloat {
    // Reserve both the outer margin and the gap next to the button. The
    // middle of a tall panel scrolls instead of covering its own toggle.
    let above = screen.maxY - anchor.maxY - 18
    let below = anchor.minY - screen.minY - 18
    return max(146, floor(max(above, below)))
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

private final class HUDPanel: NSPanel {
  let takesKeys: Bool
  var onClose: (() -> Void)?
  var dismissOnBlur = true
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
  override var canBecomeKey: Bool { takesKeys && dismissOnBlur }
  override var canBecomeMain: Bool { false }
  override func cancelOperation(_ sender: Any?) { onClose?() }
  override func keyDown(with event: NSEvent) {
    if event.keyCode == 53 { onClose?() } else { super.keyDown(with: event) }
  }
  override func resignKey() {
    super.resignKey()
    if isVisible && dismissOnBlur { onClose?() }
  }
}

private final class RingView: NSView {
  var hasDraft = false { didSet { needsDisplay = true } }
  var reading = HUDReading(data: [:], project: "") {
    didSet {
      if oldValue.percentLabel != reading.percentLabel || oldValue.fraction != reading.fraction
        || oldValue.reason != reading.reason || oldValue.level != reading.level
        || oldValue.isHistorical != reading.isHistorical
      {
        needsDisplay = true
      }
    }
  }
  var toggle: (() -> Void)?
  var move: ((CGPoint, Bool) -> Void)?
  private var start: CGPoint?
  private var missedRelease = false
  private var initial = CGPoint.zero
  private var hovered = false { didSet { needsDisplay = true } }
  private var tracking: NSTrackingArea?
  private(set) var dragging = false
  var pressed: Bool { start != nil }

  override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
  override func resetCursorRects() { addCursorRect(bounds, cursor: .pointingHand) }
  override func updateTrackingAreas() {
    super.updateTrackingAreas()
    if let tracking { removeTrackingArea(tracking) }
    let next = NSTrackingArea(
      rect: bounds, options: [.activeAlways, .mouseEnteredAndExited, .inVisibleRect],
      owner: self, userInfo: nil)
    addTrackingArea(next)
    tracking = next
  }
  override func mouseEntered(with event: NSEvent) { hovered = true }
  override func mouseExited(with event: NSEvent) { hovered = false }

  func begin(at point: CGPoint) {
    missedRelease = false
    start = point
    initial = CGPoint(x: window?.frame.midX ?? 0, y: window?.frame.midY ?? 0)
    dragging = false
    needsDisplay = true
  }
  func cancelPress() {
    start = nil
    dragging = false
    missedRelease = false
    needsDisplay = true
  }
  func waitForRelease(buttonDown: Bool) -> Bool {
    guard pressed else { return false }
    // An activation or timer callback can beat an already queued mouseUp.
    // Recover on the next tick if the window really lost the event.
    defer { missedRelease = !buttonDown }
    return buttonDown || !missedRelease
  }
  func advance(to point: CGPoint, released: Bool) {
    guard let start else { return }
    defer { if released { cancelPress() } }
    let dx = point.x - start.x
    let dy = point.y - start.y
    if dragging || (!released && hypot(dx, dy) >= 3) {
      dragging = true
      move?(CGPoint(x: initial.x + dx, y: initial.y + dy), released)
    } else if released && hypot(dx, dy) < 3 && window?.frame.contains(point) == true {
      toggle?()
    }
  }
  override func mouseDown(with event: NSEvent) { begin(at: NSEvent.mouseLocation) }
  override func mouseDragged(with event: NSEvent) {
    advance(to: NSEvent.mouseLocation, released: false)
  }
  override func mouseUp(with event: NSEvent) { advance(to: NSEvent.mouseLocation, released: true) }
  override func accessibilityPerformPress() -> Bool {
    toggle?()
    return true
  }

  override func draw(_ dirtyRect: NSRect) {
    let c = CGPoint(x: bounds.midX, y: bounds.midY)
    let base =
      pressed ? Terminal.rgb(41, 61, 66) : hovered ? Terminal.rgb(24, 42, 49) : Terminal.base
    base.setFill()
    NSBezierPath(ovalIn: bounds.insetBy(dx: 0.25, dy: 0.25)).fill()
    let radius: CGFloat = pressed ? 11.5 : 12.25
    let track = NSBezierPath(
      ovalIn: CGRect(x: c.x - radius, y: c.y - radius, width: 2 * radius, height: 2 * radius))
    track.lineWidth = hovered ? 2.75 : 2.25
    (reading.pct == nil ? Terminal.slate : Terminal.rgb(60, 78, 88)).setStroke()
    if reading.pct == nil { track.setLineDash([2.7, 2.8], count: 2, phase: 0) }
    track.stroke()
    reading.accent.setStroke()
    if reading.fraction == 1 {
      track.stroke()
    } else if reading.fraction > 0 {
      let arc = NSBezierPath()
      arc.appendArc(
        withCenter: c, radius: radius, startAngle: 90, endAngle: 90 - reading.fraction * 360,
        clockwise: true)
      arc.lineCapStyle = .round
      arc.lineWidth = track.lineWidth
      arc.stroke()
    }
    let text = reading.reason == "offline" ? "×" : reading.percentLabel
    let number = NSMutableAttributedString(
      string: text,
      attributes: [
        .font: NSFont.monospacedSystemFont(
          ofSize: text.count > 3 ? 7.5 : text.count == 3 ? 9 : 10, weight: .bold),
        .foregroundColor: reading.needsAttention ? reading.accent : Terminal.ink,
      ])
    if reading.pct != nil && text.count <= 2 {
      number.append(
        NSAttributedString(
          string: "%",
          attributes: [
            .font: NSFont.monospacedSystemFont(ofSize: 7, weight: .semibold),
            .foregroundColor: Terminal.ink,
          ]))
    }
    let size = number.size()
    number.draw(at: CGPoint(x: c.x - size.width / 2, y: c.y - size.height / 2))
    func mark(at y: CGFloat, color: NSColor) {
      let dot = NSBezierPath(ovalIn: CGRect(x: bounds.maxX - 7, y: y, width: 5, height: 5))
      base.setStroke()
      dot.lineWidth = 2.5
      dot.stroke()
      color.setFill()
      dot.fill()
    }
    if reading.isHistorical
      || (reading.level > 0 && !["near-limit", "context"].contains(reading.reason))
    {
      mark(at: bounds.maxY - 7, color: reading.accent)
    }
    if hasDraft { mark(at: 2, color: Terminal.rgb(119, 217, 255)) }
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
  private var pinned = false {
    didSet { board.dismissOnBlur = !pinned }
  }
  var copyHandoff: (() -> Bool)?
  var reconnect: (() -> Void)?
  private var visibleAreas: [CGRect] = []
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
    if draftGate.fingerprint != previous || (text == nil && (previewTask != nil || draft != nil)) {
      previewTask?.cancel()
      previewTask = nil
      draft = nil
    }
    guard ready, let text else { return }
    previewTask = Task { [weak self] in
      let result = await DraftPreview.evaluate(text)
      guard let self, !Task.isCancelled, self.previewsDrafts, self.reading.reason != "offline",
        self.alignment == "Aligned",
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
    board.onClose = { [weak self] in
      guard let self, !self.control.pressed else { return }
      self.close()
    }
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
      if pointAfter != nil { onPointResult?(false) }
      if lookupWindow != nil || pointAfter != nil { clearPicker() }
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
      guard self.enabled, self.following, !self.control.pressed, !self.inMenuMode,
        NSWorkspace.shared.frontmostApplication?.processIdentifier == window.pid
      else { return }
      self.pickerRect = match.map { HUDPlacement.screenRect($0, mainHeight: mainHeight) }
      self.nextLookup = match == nil ? ProcessInfo.processInfo.systemUptime + 1.3 : 0
      self.attach(
        window.id, frame: HUDPlacement.screenRect(window.bounds, mainHeight: mainHeight),
        visible: visible)
      if point != nil { self.onPointResult?(self.alignment == "Aligned") }
      if self.previewsDrafts, self.reading.reason != "offline", self.alignment == "Aligned",
        let match
      {
        let sample = await picker.focusedDraft(in: window, near: match)
        guard !Task.isCancelled, self.previewsDrafts, self.reading.reason != "offline",
          self.lookupWindow == window,
          NSWorkspace.shared.frontmostApplication?.processIdentifier == window.pid
        else { return }
        self.sampleDraft(sample)
      } else {
        self.sampleDraft(nil)
      }
    }
  }
  func update(_ metrics: [String: Any], project: String) {
    if project != reading.project || metrics["reason"] as? String == "offline" {
      if project != reading.project { close() }
      sampleDraft(nil)
    }
    reading = HUDReading(data: metrics, project: project)
    control.reading = reading
    refreshRingLabel()
    if board.isVisible { renderPanel() }
  }
  private func refreshRingLabel() {
    let label =
      "Sift · \(reading.project) · \(reading.percent("pct")) context · \(reading.badge) · Picker \(following ? alignment : "Manual")"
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
    let available = reading.remaining.map { "\nContext estimate · " + $0 } ?? ""
    control.toolTip =
      label + available + suggestion + spacing + "\nClick for details or drag to reposition."
    control.setAccessibilityLabel(label + available + suggestion)
  }
  func unavailable(_ message: String) {
    update(["reason": "offline", "advice": message], project: reading.project)
  }

  private func followWindow() {
    guard timer != nil, !inMenuMode else { return }
    if control.pressed {
      if NSWorkspace.shared.frontmostApplication?.bundleIdentifier == "com.openai.codex",
        control.waitForRelease(buttonDown: NSEvent.pressedMouseButtons & 1 != 0)
      {
        return
      }
      control.cancelPress()
    }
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
      visibleAreas = visible.filter { $0.width >= 36 && $0.height >= 36 }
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
    let desired = CGPoint(x: base.x + offset.x, y: base.y + offset.y)
    let p =
      aligned
      ?? HUDPlacement.clamp(desired, to: visibleAreas.first { $0.contains(desired) } ?? visible)
    let moved = moveRing(p)
    if moved { refreshRingLabel() }
    if !testing && !ring.isVisible { ring.orderFrontRegardless() }
    if board.isVisible && (moved || changed) {
      popupAnchor = ring.frame
      renderPanel()
    }
  }
  private func hide() {
    if control.pressed { control.cancelPress() }
    visibleAreas = []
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
    let display = visibleAreas.first { $0.contains(point) } ?? area
    let p = HUDPlacement.clamp(point, to: display)
    moveRing(p)
    if commit {
      if following { setFollowing(false) }
      refreshRingLabel()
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
    pinned = false
    renderPanel()
    board.makeKeyAndOrderFront(nil)
    // Only observe the fact of an outside click while the panel is open.
    monitor = NSEvent.addGlobalMonitorForEvents(matching: [
      .leftMouseDown, .rightMouseDown, .otherMouseDown,
    ]) { [weak self] _ in
      if self?.pinned == false { self?.close() }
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
    pinned = false
    popupAnchor = nil
    if board.isVisible { board.orderOut(nil) }
    hiding = false
  }
  private func toggleDetails() {
    expanded.toggle()
    renderPanel()
  }
  private func togglePin() {
    guard !inMenuMode, popupAnchor != nil else { return }
    pinned.toggle()
    renderPanel()
    if pinned {
      if board.isKeyWindow {
        // Give the previous app keyboard focus back without closing the HUD.
        board.orderOut(nil)
        board.orderFrontRegardless()
      }
    } else if !testing {
      board.makeKeyAndOrderFront(nil)
    }
  }
  private func renderPanel(in bounds: CGRect? = nil) {
    guard var anchor = popupAnchor else { return }
    let display =
      NSScreen.screens.first { $0.frame.contains(CGPoint(x: anchor.midX, y: anchor.midY)) }
      ?? NSScreen.main
    guard let display else { return }
    let screen = bounds ?? display.visibleFrame
    if pinned, let target { anchor = HUDPlacement.pinnedAnchor(anchor, in: target) }
    let view = PanelBody(
      reading: reading, draft: draft, expanded: expanded,
      pinned: pinned, canPin: !inMenuMode,
      maxHeight: HUDPlacement.availableHeight(around: anchor, screen: screen),
      toggle: { [weak self] in self?.toggleDetails() },
      reconnect: { [weak self] in self?.reconnect?() },
      pin: { [weak self] in self?.togglePin() },
      report: { [weak self] in
        self?.close()
        self?.openReport?()
      }, copy: { [weak self] in self?.copyHandoff?() ?? false },
      close: { [weak self] in self?.close() })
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
    let size = host.intrinsicContentSize
    let frame = HUDPlacement.popup(size, around: anchor, screen: screen)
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
    let a = "window-A" as CFString
    let b = "window-B" as CFString
    precondition(host.ownsDraft(quartz, root: a, picker: a, editor: a))
    precondition(!host.ownsDraft(quartz, root: b, picker: a, editor: b))
    precondition(!host.ownsDraft(quartz, root: a, picker: a, editor: b))
    precondition(!host.ownsDraft(.zero, root: a, picker: a, editor: a))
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
      let reserved = HUDPlacement.pinnedAnchor(ring, in: frame)
      let pop = HUDPlacement.popup(CGSize(width: 312, height: 253), around: reserved, screen: frame)
      precondition(!pop.intersects(HUDPlacement.screenRect(editor, mainHeight: 1080)))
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

  private static func checkPointer(_ hud: ComposerHUD) {
    let control = hud.control
    let before = hud.ring.frame
    let center = CGPoint(x: before.midX, y: before.midY)
    let toggle = control.toggle
    let move = control.move
    defer {
      control.toggle = toggle
      control.move = move
    }
    var taps = 0
    var positions: [CGPoint] = []
    var commits = 0
    control.toggle = { taps += 1 }
    control.move = { point, commit in
      positions.append(point)
      if commit { commits += 1 }
    }
    control.begin(at: center)
    precondition(control.waitForRelease(buttonDown: true))
    precondition(control.waitForRelease(buttonDown: false))
    control.advance(to: CGPoint(x: center.x + 1, y: center.y), released: true)
    precondition(!control.pressed && taps == 1 && positions.isEmpty)
    control.begin(at: CGPoint(x: center.x, y: before.minY + 1))
    control.advance(to: CGPoint(x: center.x, y: before.minY - 3), released: true)
    precondition(!control.pressed && taps == 1 && positions.isEmpty)
    control.begin(at: center)
    control.advance(to: CGPoint(x: center.x + 7, y: center.y - 2), released: false)
    precondition(control.dragging && commits == 0)
    let end = CGPoint(x: center.x + 27, y: center.y - 25)
    control.advance(to: end, released: true)
    precondition(!control.pressed && positions.count == 2 && positions.last == end && commits == 1)
    control.begin(at: center)
    precondition(
      control.waitForRelease(buttonDown: false) && !control.waitForRelease(buttonDown: false))
    control.cancelPress()
    control.advance(to: center, released: true)
    precondition(!control.pressed && taps == 1 && commits == 1)
    precondition(control.accessibilityPerformPress() && taps == 2)
  }

  private static func checkReadings() {
    for (value, label, color) in [
      (0.0, "0", Terminal.cursor), (79.99, "79", Terminal.cursor),
      (80.0, "80", Terminal.amber), (89.99, "89", Terminal.amber),
      (90.0, "90", Terminal.red), (99.99, "99", Terminal.red),
      (100.0, "100", Terminal.red), (130.0, "100+", Terminal.red),
    ] {
      let r = HUDReading(data: ["pct": value, "reason": "ok"], project: "")
      precondition(r.accent == color && r.percentLabel == label && r.fraction <= 1)
    }
    for value in [Double.nan, -1.0, Double.infinity] {
      let invalid = HUDReading(data: ["pct": value], project: "")
      precondition(invalid.pct == nil && invalid.percentLabel == "—")
    }
    let waiting = HUDReading(data: ["input": 12345, "window": 0, "reason": "ok"], project: "")
    precondition(waiting.remaining == nil && waiting.badge == "Waiting for usage")
    precondition(HUDReading(data: ["reason": "idle", "pct": 7], project: "").badge == "Idle")
  }

  static func selfCheck() {
    let suite = "local.codexsift.test.\(UUID().uuidString)"
    let prefs = UserDefaults(suiteName: suite)!
    defer { prefs.removePersistentDomain(forName: suite) }
    let hud = ComposerHUD(defaults: prefs)
    hud.testing = true
    checkReadings()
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
    checkPointer(hud)
    let origin = hud.ring.frame.origin
    hud.place(CGPoint(x: origin.x + 40, y: origin.y + 48), commit: true)
    let saved = ComposerHUD(defaults: prefs)
    precondition(saved.offset == hud.offset)
    let moved = frame.offsetBy(dx: 120, dy: 40)
    hud.attach(1, frame: moved, visible: moved)
    precondition(hud.ring.frame.origin == CGPoint(x: origin.x + 145, y: origin.y + 73))
    let m: [String: Any] = [
      "pct": 31.0, "input": 80104, "window": 258400, "cache": 98.3, "active": true, "level": 0,
      "reason": "ok", "tests": "29/29 passed", "progress": "Check passed", "retries": 0,
      "tools": 13, "fresh": 14211, "rereads": 0, "output": 901, "task": "feature",
      "task_confidence": "high", "model": "Sol", "effort": "high",
      "recommendation": [
        "setting": "Sol · Medium", "action": "Adjust effort",
        "why": "Use moderate reasoning for implementation and checks.",
      ],
    ]
    hud.update(m, project: "orbit")
    hud.popupAnchor = hud.ring.frame
    hud.renderPanel()
    precondition(hud.reading.testValue == "29/29")
    precondition(hud.control.toolTip?.contains("Adjust effort · Sol · Medium") == true)
    let small = hud.board.frame.size
    print("HUD size", small)
    precondition(small.width == 312 && small.height > 190, "size \(small)")
    hud.snapshot("normal")
    hud.togglePin()
    precondition(hud.pinned && !hud.board.canBecomeKey && !hud.board.dismissOnBlur)
    hud.snapshot("pinned")
    hud.unavailable("Reconnecting")
    hud.update(m, project: "orbit")
    precondition(hud.pinned && hud.popupAnchor != nil && hud.reading.pct == 31)
    hud.togglePin()
    precondition(!hud.pinned && hud.board.canBecomeKey && hud.board.dismissOnBlur)
    precondition(!hud.previewsDrafts)
    var gate = DraftGate()
    precondition(!gate.ready("a") && !gate.ready("a") && gate.ready("a"))
    precondition(!gate.ready("a") && !gate.ready("b") && !gate.ready(nil))
    hud.setDraftPreview(true)
    hud.sampleDraft("example")
    hud.draft = DraftPreview(
      task: "docs", complexity: "light",
      recommendation: .init(
        setting: "Terra · Low", why: "A small wording change usually needs little reasoning."))
    hud.renderPanel()
    precondition(hud.control.toolTip?.contains("Draft · Docs · Light") == true)
    precondition(hud.reading.suggestedSetting == "Adjust effort · Sol · Medium")
    hud.snapshot("draft")
    let preview = hud.draft
    hud.setDraftPreview(false)
    precondition(hud.draft == nil && !hud.control.hasDraft)
    hud.renderPanel()
    hud.toggleDetails()
    precondition(hud.board.frame.height > small.height)
    hud.snapshot("expanded")
    let short = CGRect(x: 0, y: 0, width: 800, height: 600)
    for y in [45, 285, 525] {
      let anchor = CGRect(x: 400, y: y, width: 30, height: 30)
      hud.popupAnchor = anchor
      hud.renderPanel(in: short)
      precondition(
        short.contains(hud.board.frame) && !anchor.intersects(hud.board.frame),
        "HUD overlaps button \(anchor) with \(hud.board.frame)")
      if y == 285 { hud.snapshot("short") }
    }
    hud.popupAnchor = hud.ring.frame
    var warning = m
    warning["pct"] = 92.0
    warning["input"] = 237728
    warning["level"] = 2
    warning["reason"] = "near-limit"
    warning["advice"] = "Context reached 90%. Save a short handoff before the next major change."
    hud.update(warning, project: "orbit")
    hud.toggleDetails()
    precondition(hud.reading.showTip && hud.board.frame.height > small.height)
    hud.snapshot("warning")
    var caution = warning
    caution["pct"] = 80.0
    caution["input"] = 206720
    caution["level"] = 1
    caution["reason"] = "context"
    caution["advice"] = "Context reached 80%. Prepare a handoff before changing tasks."
    hud.update(caution, project: "orbit")
    hud.renderPanel()
    hud.snapshot("handoff")
    var failed = m
    failed["level"] = 1
    failed["reason"] = "failed"
    failed["progress"] = "Check failed"
    failed["tests"] = "28/29 passed · 1 failed"
    failed["recommendation"] = [
      "setting": "Sol · High", "action": "Keep",
      "why": "Inspect the first failure before changing the model or effort.",
    ]
    failed["advice"] = "Check the first failure before retrying."
    hud.update(failed, project: "orbit")
    hud.renderPanel()
    precondition(hud.reading.testValue == "Failed" && hud.reading.checkSymbol == "xmark")
    hud.snapshot("failed")
    hud.setDraftPreview(true)
    hud.draft = preview
    hud.renderPanel()
    precondition(hud.control.hasDraft && hud.reading.needsAttention)
    hud.snapshot("failed-draft")
    hud.setDraftPreview(false)
    precondition(hud.draft == nil && !hud.control.hasDraft)
    warning["reason"] = "stale"
    warning["stale"] = true
    warning["advice"] = "No recent activity. This is the last known reading."
    hud.update(warning, project: "orbit")
    hud.renderPanel()
    precondition(
      hud.reading.isHistorical && !hud.reading.needsAttention
        && hud.reading.suggestedSetting == nil && hud.reading.accent == Terminal.slate)
    hud.snapshot("stale")
    var fullWindow = warning
    fullWindow["stale"] = false
    fullWindow["reason"] = "near-limit"
    fullWindow["advice"] = "Save a short handoff before the next major change."
    fullWindow["pct"] = 100.0
    fullWindow["input"] = 258400
    hud.update(fullWindow, project: "orbit")
    hud.renderPanel()
    precondition(hud.reading.remaining == "0 left")
    hud.snapshot("full")
    var excess = m
    excess["input"] = 261000
    excess["pct"] = 101.0
    excess["reason"] = "near-limit"
    hud.update(excess, project: "orbit")
    hud.renderPanel()
    precondition(hud.reading.remaining == "Over limit" && hud.reading.fraction == 1)
    hud.snapshot("over-limit")
    hud.update(
      ["reason": "missing", "advice": "Start a Codex task in this project."],
      project: "orbit")
    hud.renderPanel()
    precondition(hud.reading.pct == nil && hud.reading.badge == "Waiting for activity")
    hud.snapshot("waiting")
    hud.unavailable("Reconnecting in five seconds.")
    hud.renderPanel()
    precondition(hud.reading.pct == nil && hud.reading.suggestion == nil && hud.draft == nil)
    hud.snapshot("offline")
    hud.close()
    hud.setEnabled(false)
    precondition(!hud.enabled && hud.target == nil && hud.popupAnchor == nil)
    print(
      "HUD placement, pointer, pin, short displays, thresholds, live, stale and offline states OK")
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
