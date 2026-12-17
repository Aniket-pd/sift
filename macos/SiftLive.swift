import Cocoa

// A watcher can print a valid first line and immediately exit. Only a
// sustained stream of readings earns a fresh retry budget.
private struct MonitorRecovery {
  private var firstReading: TimeInterval?
  private var failures = 0

  mutating func received(at now: TimeInterval) {
    if let firstReading {
      if now - firstReading >= 20 { failures = 0 }
    } else {
      firstReading = now
    }
  }

  mutating func shouldRetry() -> Bool {
    failures += 1
    firstReading = nil
    return failures <= 3
  }

  static func selfCheck() {
    var reconnect = MonitorRecovery()
    for attempt in 1...4 {
      reconnect.received(at: Double(attempt * 5))
      precondition(reconnect.shouldRetry() == (attempt <= 3))
    }
    reconnect.received(at: 30)
    reconnect.received(at: 50)
    precondition(reconnect.shouldRetry())
  }
}

// A menu bar accessory. All parsing stays in the same offline Python monitor as the CLI.
@main @MainActor
final class SiftLive: NSObject, NSApplicationDelegate, NSMenuDelegate {
  static func main() {
    let app = NSApplication.shared
    let delegate = SiftLive()
    app.setActivationPolicy(.accessory)
    app.delegate = delegate
    withExtendedLifetime(delegate) { app.run() }
  }

  let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
  let menu = NSMenu()
  let info = NSMenuItem()
  let config = NSMenuItem()
  let suggested = NSMenuItem()
  let draftAdvice = NSMenuItem()
  let previewDrafts = NSMenuItem()
  private var advisedTurn: String?
  private var advisedAt = Date.distantPast
  let taskType = NSMenuItem()
  let outcome = NSMenuItem()
  private var currentTurn: String?
  private var openedTurn: String?
  var saving = false
  let context = NSMenuItem()
  let cache = NSMenuItem()
  let tokens = NSMenuItem()
  let tools = NSMenuItem()
  let checks = NSMenuItem()
  let progress = NSMenuItem()
  let snooze = NSMenuItem()
  let hint = NSTextField(wrappingLabelWithString: "Starting Sift…")
  let defaults = UserDefaults.standard
  var pipe: Pipe?
  var monitor: Process?
  var pending = Data()
  private var generation = 0
  var notice: NSPanel?
  var quitting = false
  var lastUpdate = Date()
  private var recovery = MonitorRecovery()
  var pausedUntil = Date.distantPast
  let overlay = ComposerHUD()
  let showRing = NSMenuItem()
  let followPicker = NSMenuItem()
  let pointPicker = NSMenuItem()
  let panelMenu = NSMenuItem()
  let endPanel = NSMenuItem()
  var panelEnabled = CommandLine.arguments.contains("--panel")
  var panelURL: String?
  var copyWhenReady = false
  var root = ""
  var tool: String { Bundle.main.path(forResource: "codex-sift", ofType: nil)! }
  var selfTest: Bool { CommandLine.arguments.contains("--self-check") }

  func applicationDidFinishLaunching(_ notification: Notification) {
    menu.autoenablesItems = false
    menu.delegate = self
    item.button?.title = "Sift …"
    item.menu = menu
    draftAdvice.isEnabled = false
    draftAdvice.isHidden = true
    menu.addItem(draftAdvice)
    overlay.onDraftChange = { [weak self] draft in
      self?.draftAdvice.isHidden = draft == nil
      self?.draftAdvice.title =
        draft.map { $0.title + " · " + ($0.recommendation.setting ?? "Wait") } ?? ""
      self?.draftAdvice.toolTip = draft?.recommendation.why
    }
    for label in [info, config, suggested, context, cache, tokens, tools, checks, progress] {
      label.isEnabled = false
      menu.addItem(label)
    }
    menu.addItem(.separator())
    let note = NSMenuItem()
    let container = NSView(frame: NSRect(x: 0, y: 0, width: 356, height: 84))
    hint.frame = NSRect(x: 16, y: 2, width: 320, height: 76)
    hint.font = NSFont.systemFont(ofSize: 13, weight: .medium)
    hint.maximumNumberOfLines = 4
    container.addSubview(hint)
    note.view = container
    menu.addItem(note)
    addChoices(
      taskType, name: "Task type",
      values: [
        "feature", "bugfix", "refactor", "test", "review", "research", "docs", "design", "explain",
        "maintenance", "workflow", "other",
      ])
    addChoices(outcome, name: "Turn outcome", values: ["solved", "partial", "failed"])
    action("Open live HUD", #selector(openHUD))
    action("Preview copied prompt", #selector(previewCopied))
    previewDrafts.title = "Preview focused Codex drafts"
    previewDrafts.target = self
    previewDrafts.action = #selector(toggleDrafts)
    menu.addItem(previewDrafts)
    showRing.title = "Show ring in Codex"
    showRing.target = self
    showRing.action = #selector(toggleRing)
    showRing.state = overlay.enabled ? .on : .off
    menu.addItem(showRing)
    followPicker.target = self
    followPicker.action = #selector(togglePicker)
    menu.addItem(followPicker)
    pointPicker.title = "Point to model picker…"
    pointPicker.target = self
    pointPicker.action = #selector(pointToPicker)
    menu.addItem(pointPicker)
    overlay.onAlignmentChange = { [weak self] in self?.refreshPickerMenu() }
    overlay.onPointResult = { [weak self] matched in
      self?.alert(
        matched
          ? "Aligned. The ring will follow this button while it stays available."
          : "No button found. Keep Codex in front and point at the model name in the composer.")
    }
    refreshPickerMenu()
    action("Reset ring position", #selector(resetRing))
    panelMenu.target = self
    panelMenu.action = #selector(copyPanel)
    endPanel.title = "Stop in-app panel"
    endPanel.target = self
    endPanel.action = #selector(stopPanel)
    menu.addItem(panelMenu)
    menu.addItem(endPanel)
    updatePanelMenu()
    overlay.openReport = { [weak self] in self?.report() }
    overlay.copyHandoff = { [weak self] in self?.writeHandoff(.general) ?? false }
    overlay.reconnect = { [weak self] in
      guard let self else { return }
      guard self.validRoot else {
        self.choose()
        return
      }
      self.recovery = MonitorRecovery()
      self.start()
    }
    menu.addItem(.separator())
    action("Open context report", #selector(report))
    action("Copy handoff instruction", #selector(copyHandoff))
    menu.addItem(.separator())
    if !selfTest, let expiry = defaults.object(forKey: "mutedUntil") as? Date, expiry > Date() {
      pausedUntil = expiry
    }
    snooze.title = pausedUntil > Date() ? "Resume alerts" : "Mute alerts for 30 minutes"
    snooze.target = self
    snooze.action = #selector(mute)
    menu.addItem(snooze)
    action("Choose project…", #selector(choose))
    action("Quit Sift", #selector(quit))
    if selfTest {
      MonitorRecovery.selfCheck()
      render([
        "pct": 91.2, "cache": 97.0, "active": true, "advice": "Check this project.",
        "fresh": 1209, "output": 50, "calls": 2, "tools": 7, "retries": 1, "rereads": 2,
        "task": "feature", "task_source": "request", "task_confidence": "high",
        "model": "example", "effort": "medium", "id": "012345abcdef", "phase": "completed",
        "progress": "Check passed", "tests": "20/20 passed", "level": 2, "notify": true,
      ])
      precondition(item.button?.title.contains("91%") == true)
      precondition(checks.title.contains("20/20") && tools.title.contains("7"))
      precondition(hint.stringValue == "Check this project.")
      precondition(notice?.contentView?.subviews.count == 2)
      precondition(taskType.title.contains("Feature") && taskType.title.contains("Auto"))
      precondition(taskType.submenu?.items.last?.state == .on)
      let scratch = NSPasteboard.withUniqueName()
      precondition(writeHandoff(scratch))
      precondition(scratch.string(forType: .string)?.contains("Omit secrets") == true)
      precondition(scratch.string(forType: .string)?.contains("current chat") == true)
      scratch.releaseGlobally()
      refreshLabels([
        "id": "012345abcdef", "task": "review", "task_source": "manual", "calls": 1,
        "phase": "completed",
      ])
      precondition(taskType.title.contains("Review") && !taskType.title.contains("Auto"))
      precondition(config.title.contains("medium") && taskType.isEnabled && outcome.isEnabled)
      precondition(
        (outcome.submenu?.items.first?.representedObject as? [String]) == [
          "label", "012345abcdef", "--outcome", "solved",
        ])
      menuWillOpen(menu)
      precondition(canLabel("012345abcdef"))
      refreshLabels(["id": "abcdef012345", "calls": 1, "phase": "completed"])
      precondition(!canLabel("012345abcdef") && !canLabel("abcdef012345"))
      menuWillOpen(menu)
      precondition(canLabel("abcdef012345"))
      mute()
      notice = nil
      render(["notify": true, "advice": "Muted test"])
      precondition(notice == nil && !outcome.isEnabled && !taskType.isEnabled)
      panelURL = "synthetic"
      showUnavailable("Offline", hint: "Reconnecting")
      precondition(panelURL == nil && !taskType.isEnabled && !outcome.isEnabled)
      precondition(item.button?.toolTip == "Reconnecting" && suggested.isHidden)
      precondition(info.title == "Offline" && !validRoot)
      precondition(
        [context, cache, checks, tools, tokens, progress, config].allSatisfy { $0.isHidden })
      render([
        "stale": true, "phase": "unfinished", "id": "test", "calls": 2, "pct": 82,
        "reason": "stale",
      ])
      precondition(!context.isHidden && info.title.contains("Last reading") && !taskType.isEnabled)
      print("Offline reset, last-known data and private handoff clipboard OK")
      ComposerHUD.selfCheck()
      print("Menu bar, metric bindings, alert panel and mute OK")
      if Bundle.main.path(forResource: "codex-sift", ofType: nil) != nil {
        Task {
          let draft = await DraftPreview.evaluate("Fix a typo in the README")
          precondition(draft?.task == "docs" && draft?.complexity == "light")
          overlay.onDraftChange?(draft)
          precondition(!draftAdvice.isHidden && draftAdvice.title.contains("Draft · Docs"))
          overlay.onDraftChange?(nil)
          precondition(draftAdvice.isHidden)
          print("Draft pipe, classifier and preview menu OK")
          NSApp.terminate(nil)
        }
      } else {
        NSApp.terminate(nil)
      }
      return
    }
    root = defaults.string(forKey: "project") ?? ""
    if let flag = CommandLine.arguments.firstIndex(of: "--project"),
      CommandLine.arguments.count > flag + 1
    {
      root = CommandLine.arguments[flag + 1]
    }
    if !validRoot {
      root = ""
      showUnavailable("Choose project", hint: "Choose a project folder to start monitoring.")
      choose()
    } else {
      start()
    }
    if CommandLine.arguments.contains("--request-picker-access"), overlay.following,
      !AXIsProcessTrusted()
    {
      requestPickerAccess()
    }
    Timer.scheduledTimer(withTimeInterval: 15, repeats: true) { [weak self] _ in
      MainActor.assumeIsolated {
        guard let self else { return }
        if self.pausedUntil != .distantPast && self.pausedUntil <= Date() {
          self.pausedUntil = .distantPast
          self.defaults.removeObject(forKey: "mutedUntil")
          self.snooze.title = "Mute alerts for 30 minutes"
        }
        if self.monitor != nil && Date().timeIntervalSince(self.lastUpdate) > 40 {
          self.connectionLost()
        }
      }
    }
  }

  func addChoices(_ parent: NSMenuItem, name: String, values: [String]) {
    let choices = NSMenu()
    parent.title = name
    parent.isEnabled = false
    for value in values + ["clear"] {
      if value == "clear" { choices.addItem(.separator()) }
      let option = NSMenuItem(
        title: value.capitalized, action: #selector(saveLabel(_:)), keyEquivalent: "")
      if parent === taskType && value == "clear" { option.title = "Automatic" }
      option.target = self
      option.identifier = NSUserInterfaceItemIdentifier(value)
      choices.addItem(option)
    }
    parent.submenu = choices
    menu.addItem(parent)
  }

  func menuWillOpen(_ menu: NSMenu) {
    if menu === self.menu { openedTurn = currentTurn }
  }

  private func canLabel(_ id: String) -> Bool {
    !id.isEmpty && openedTurn == id && currentTurn == id
  }

  func refreshLabels(_ m: [String: Any]) {
    let id = m["id"] as? String
    let ready =
      (m["calls"] as? Int ?? 0) > 0 && id != nil && !saving && (m["stale"] as? Bool != true)
    currentTurn = ready ? id : nil
    for (parent, key, title) in [
      (taskType, "task", "Task type"), (outcome, "outcome", "Turn outcome"),
    ] {
      let value = m[key] as? String
      parent.title = title + (value.map { "    " + $0.capitalized } ?? "")
      let automatic = parent === taskType && m["task_source"] as? String != "manual"
      if parent === taskType {
        let confidence = m["task_confidence"] as? String
        let suffix = confidence.map { " · Auto (\($0))" } ?? ""
        parent.title = title + "    " + (value?.capitalized ?? "Unclassified") + suffix
        parent.toolTip = m["task_reason"] as? String
      }
      parent.isEnabled =
        ready && (key == "task" || ["completed", "aborted"].contains(m["phase"] as? String ?? ""))
      for option in parent.submenu?.items ?? [] {
        guard let name = option.identifier?.rawValue else { continue }
        option.state = (automatic ? name == "clear" : value == name) ? .on : .off
        option.representedObject = ["label", id ?? "", "--" + key, name]
      }
    }
  }

  @objc func saveLabel(_ sender: NSMenuItem) {
    guard validRoot, !saving, let args = sender.representedObject as? [String], args.count == 4
    else { return }
    guard canLabel(args[1]) else {
      alert("The active turn changed. Reopen the Sift menu to label the current turn.")
      return
    }
    let p = process(args)
    p.standardOutput = FileHandle.nullDevice
    saving = true
    taskType.isEnabled = false
    outcome.isEnabled = false
    hint.stringValue = "Saving locally…"
    p.terminationHandler = { [weak self] proc in
      DispatchQueue.main.async {
        guard let self else { return }
        self.saving = false
        if proc.terminationStatus != 0 {
          self.alert("Sift couldn't save that label. Reopen the report and check the turn ID.")
        }
      }
    }
    do { try p.run() } catch {
      saving = false
      hint.stringValue = "Unable to save the label. Check access to Python."
    }
  }

  func action(_ title: String, _ selector: Selector) {
    let entry = NSMenuItem(title: title, action: selector, keyEquivalent: "")
    entry.target = self
    menu.addItem(entry)
  }

  func process(_ args: [String]) -> Process {
    let p = Process()
    p.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
    p.arguments = ["-I", tool] + args + ["--project-root", root]
    p.currentDirectoryURL = FileManager.default.homeDirectoryForCurrentUser
    p.standardError = FileHandle.nullDevice
    p.standardInput = FileHandle.nullDevice
    return p
  }

  private var validRoot: Bool {
    guard !root.isEmpty, root.hasPrefix("/") else { return false }
    var directory: ObjCBool = false
    return FileManager.default.fileExists(atPath: root, isDirectory: &directory)
      && directory.boolValue
  }

  private func showUnavailable(_ title: String, hint message: String) {
    panelURL = nil
    updatePanelMenu()
    refreshLabels([:])
    notice?.orderOut(nil)
    suggested.isHidden = true
    suggested.toolTip = nil
    for field in [context, cache, checks, tools, tokens, progress, config] {
      field.isHidden = true
      field.title = ""
    }
    info.title = title
    item.button?.title = "Sift · " + title
    item.button?.image = nil
    item.button?.toolTip = message
    hint.stringValue = message
    overlay.unavailable(message)
  }

  private func connectionLost() {
    stop()
    let retry = recovery.shouldRetry() && validRoot && !quitting
    if !retry { panelEnabled = false }
    copyWhenReady = false
    showUnavailable(
      "Offline",
      hint: retry
        ? "Monitor stopped. Reconnecting in five seconds."
        : "Choose a project again to restart the monitor.")
    guard retry else { return }
    let ticket = generation
    DispatchQueue.main.asyncAfter(deadline: .now() + 5) { [weak self] in
      guard let self, self.generation == ticket, !self.quitting else { return }
      self.start()
    }
  }

  func stop() {
    generation += 1
    pipe?.fileHandleForReading.readabilityHandler = nil
    monitor?.terminationHandler = nil
    if monitor?.isRunning == true { monitor?.terminate() }
    monitor = nil
    pipe = nil
    pending.removeAll()
  }

  func start() {
    stop()
    guard validRoot else {
      showUnavailable("Choose project", hint: "Choose an accessible project folder.")
      overlay.stop()
      return
    }
    showUnavailable("Connecting", hint: "Waiting for local Codex activity.")
    overlay.update(
      ["reason": "missing", "advice": "Waiting for local Codex activity."],
      project: URL(fileURLWithPath: root).lastPathComponent)
    overlay.start()
    defaults.set(root, forKey: "project")
    item.button?.title = "Sift …"
    lastUpdate = Date()
    panelURL = nil
    updatePanelMenu()
    let p = process(["watch", "--json"] + (panelEnabled ? ["--panel"] : []))
    let events = Pipe()
    monitor = p
    pipe = events
    p.standardOutput = events
    events.fileHandleForReading.readabilityHandler = { [weak self, weak p] reader in
      let piece = reader.availableData
      if piece.isEmpty {
        reader.readabilityHandler = nil
        return
      }
      DispatchQueue.main.async { [weak self, weak p] in
        guard let self, let p, p === self.monitor else { return }
        self.pending.append(piece)
        while let i = self.pending.firstIndex(of: 10) {
          let line = self.pending.prefix(upTo: i)
          self.pending.removeSubrange(...i)
          if let metrics = try? JSONSerialization.jsonObject(with: line) as? [String: Any] {
            if let link = metrics["panel_url"] as? String {
              self.panelURL = link
              self.updatePanelMenu()
              if self.copyWhenReady { self.copyPanel() }
            } else {
              self.render(metrics)
            }
          }
        }
      }
    }
    p.terminationHandler = { [weak self] proc in
      DispatchQueue.main.async {
        guard let self, self.monitor === proc, !self.quitting else { return }
        self.connectionLost()
      }
    }
    do { try p.run() } catch {
      connectionLost()
    }
  }

  func render(_ m: [String: Any]) {
    for field in [context, cache, checks, tools, tokens, progress, config] {
      field.isHidden = false
    }
    lastUpdate = Date()
    recovery.received(at: ProcessInfo.processInfo.systemUptime)
    overlay.update(m, project: URL(fileURLWithPath: root).lastPathComponent)
    let number: (String) -> String = { k in (m[k] as? Int)?.formatted() ?? "—" }
    let percent: (String) -> String = { k in
      guard let n = m[k] as? NSNumber else { return "—" }
      return String(format: "%.1f%%", n.doubleValue)
    }
    let active = m["active"] as? Bool ?? false
    let reading = HUDReading(data: m, project: "")
    let status = reading.isHistorical ? "Last reading" : active ? "Working" : "Idle"
    let severity = m["level"] as? Int ?? 0
    let pct = reading.pct.map { $0 > 100 ? "100+%" : reading.percentLabel + "%" } ?? "–"
    let icon =
      severity == 2
      ? "exclamationmark.triangle.fill"
      : (severity == 1 ? "exclamationmark.circle" : "gauge.with.dots.needle.50percent")
    item.button?.image = NSImage(systemSymbolName: icon, accessibilityDescription: "Codex context")
    item.button?.imagePosition = .imageLeading
    item.button?.title = reading.isHistorical ? " Sift · Last \(pct)" : " Sift \(pct)"
    info.title =
      "\(URL(fileURLWithPath:root).lastPathComponent)  ·  \(status)  ·  \(number("calls")) requests"
    config.title =
      "\(m["model"] as? String ?? "Unknown model")    ·    \(m["effort"] as? String ?? "unknown") effort"
    let recommendation = reading.suggestedSetting
    suggested.isHidden = recommendation == nil
    suggested.title = recommendation ?? ""
    suggested.toolTip = reading.suggestion?["why"] as? String
    refreshLabels(m)
    context.title = "Context    \(number("input")) / \(number("window"))   (\(percent("pct")))"
    cache.title = "Cache reuse    \(percent("cache"))   ·   Last \(number("samples")) calls"
    tokens.title = "This turn    \(number("fresh")) fresh   ·   \(number("output")) output"
    tools.title =
      "Tools \(number("tools"))   ·   Rereads \(number("rereads"))   ·   Retries \(number("retries"))"
    checks.title = "Tests    \(m["tests"] as? String ?? "Unknown")"
    progress.title = m["progress"] as? String ?? "Waiting for a task"
    let message = m["advice"] as? String ?? ""
    hint.stringValue = message
    item.button?.toolTip = info.title + "\n" + context.title + "\n" + tools.title + "\n" + message
    if !reading.isHistorical, m["notify"] as? Bool == true && Date() >= pausedUntil {
      alert(message, accent: reading.accent)
    } else if let recommendation, let id = m["id"] as? String,
      let action = reading.suggestion?["action"] as? String, action != "Keep",
      active, severity == 0, !selfTest, Date() >= pausedUntil,
      m["task_source"] as? String == "manual" || m["task_confidence"] as? String == "high",
      id != advisedTurn, Date().timeIntervalSince(advisedAt) >= 300
    {
      advisedTurn = id
      advisedAt = Date()
      alert("Next request · " + recommendation + "\n" + (suggested.toolTip ?? ""))
    }
  }

  // A transient, non-activating panel avoids interrupting typing or requesting notification access.
  func alert(_ message: String, accent: NSColor = Terminal.cursor) {
    guard let screen = item.button?.window?.screen ?? NSScreen.main else { return }
    notice?.orderOut(nil)
    let bounds = screen.visibleFrame
    let rect = NSRect(x: bounds.maxX - 380, y: bounds.maxY - 132, width: 364, height: 116)
    let panel = NSPanel(
      contentRect: rect, styleMask: [.nonactivatingPanel, .borderless], backing: .buffered,
      defer: false)
    panel.isOpaque = false
    panel.backgroundColor = .clear
    panel.level = .floating
    panel.hasShadow = true
    panel.ignoresMouseEvents = true
    panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .transient]
    let box = NSView(frame: NSRect(origin: .zero, size: rect.size))
    box.wantsLayer = true
    box.layer?.cornerRadius = 9
    box.layer?.backgroundColor = Terminal.base.cgColor
    box.layer?.borderColor = Terminal.rgb(61, 80, 90).cgColor
    box.layer?.borderWidth = 1
    let title = NSTextField(labelWithString: ">_ sift / codex")
    title.textColor = accent
    title.font = NSFont.monospacedSystemFont(ofSize: 14, weight: .bold)
    title.frame = NSRect(x: 18, y: 81, width: 328, height: 20)
    box.addSubview(title)
    let detail = NSTextField(wrappingLabelWithString: message)
    detail.font = NSFont.monospacedSystemFont(ofSize: 12, weight: .regular)
    detail.textColor = Terminal.ink
    detail.frame = NSRect(x: 18, y: 6, width: 328, height: 70)
    box.addSubview(detail)
    panel.contentView = box
    notice = panel
    if !selfTest { panel.orderFrontRegardless() }
    DispatchQueue.main.asyncAfter(deadline: .now() + 8) { [weak panel] in panel?.orderOut(nil) }
  }

  @objc func mute() {
    let resume = pausedUntil > Date()
    pausedUntil = resume ? .distantPast : Date().addingTimeInterval(1800)
    if !selfTest {
      if resume {
        defaults.removeObject(forKey: "mutedUntil")
      } else {
        defaults.set(pausedUntil, forKey: "mutedUntil")
      }
    }
    snooze.title = resume ? "Mute alerts for 30 minutes" : "Resume alerts"
    notice?.orderOut(nil)
  }
  @objc func openHUD() {
    DispatchQueue.main.async { [weak self] in
      guard let self else { return }
      guard self.validRoot else {
        self.choose()
        return
      }
      self.overlay.openFromMenu(self.item.button)
    }
  }
  func updatePanelMenu() {
    endPanel.isHidden = !panelEnabled
    panelMenu.title =
      panelEnabled
      ? (panelURL == nil ? "Starting local panel…" : "Copy in-app HUD link")
      : "Start panel and copy HUD link"
    panelMenu.isEnabled = validRoot && (!panelEnabled || panelURL != nil)
  }

  @objc func copyPanel() {
    guard validRoot else {
      choose()
      return
    }
    guard let link = panelURL else {
      panelEnabled = true
      copyWhenReady = true
      start()
      return
    }
    copyWhenReady = false
    NSPasteboard.general.clearContents()
    NSPasteboard.general.setString(link, forType: .string)
    alert("Link copied. Open it in the Codex browser panel on this Mac.")
  }
  @objc func stopPanel() {
    panelEnabled = false
    copyWhenReady = false
    start()
  }

  @objc func toggleRing() {
    guard validRoot || overlay.enabled else {
      choose()
      return
    }
    overlay.setEnabled(!overlay.enabled)
    showRing.state = overlay.enabled ? .on : .off
    refreshPickerMenu()
  }

  func refreshPickerMenu() {
    previewDrafts.state = overlay.previewsDrafts ? .on : .off
    previewDrafts.title =
      overlay.previewsDrafts && overlay.alignment != "Aligned"
      ? "Preview focused Codex drafts · Paused" : "Preview focused Codex drafts"
    followPicker.state = overlay.following ? .on : .off
    followPicker.title =
      overlay.following
      ? "Follow model picker · " + (overlay.enabled ? overlay.alignment : "Hidden")
      : "Follow model picker…"
    pointPicker.isHidden = !overlay.following || !overlay.enabled || !AXIsProcessTrusted()
  }

  @objc func previewCopied() {
    guard let text = NSPasteboard.general.string(forType: .string), !text.isEmpty,
      text.utf8.count <= 8192
    else {
      alert("Copy a text prompt up to 8 KB, then preview it again.")
      return
    }
    Task {
      guard let draft = await DraftPreview.evaluate(text) else {
        alert("Could not evaluate this prompt locally.")
        return
      }
      let result = NSAlert()
      result.messageText = draft.recommendation.setting ?? "Keep your current settings"
      result.informativeText = draft.title + "\n\n" + draft.recommendation.why
      result.runModal()
    }
  }

  @objc func toggleDrafts() {
    if overlay.previewsDrafts {
      overlay.setDraftPreview(false)
    } else {
      guard validRoot else {
        choose()
        return
      }
      let prompt = NSAlert()
      prompt.messageText = "Preview unsent Codex drafts?"
      prompt.informativeText = """
        While the ring follows the picker, Sift reads the focused text area above it in the frontmost Codex window, in any project. Drafts up to 8 KB are classified locally. Sift never saves them or sends them to a model.

        A blue dot marks a preview. Hover or click for advice. You still choose the model and effort. Turn this off here anytime.
        """
      prompt.addButton(withTitle: "Enable Preview")
      prompt.addButton(withTitle: "Cancel")
      guard prompt.runModal() == .alertFirstButtonReturn else { return }
      if !overlay.following { togglePicker() }
      guard overlay.following else { return }
      overlay.setEnabled(true)
      showRing.state = .on
      overlay.setDraftPreview(true)
    }
    refreshPickerMenu()
  }

  @objc func togglePicker() {
    if overlay.following {
      overlay.setFollowing(false)
      return
    }
    guard validRoot else {
      choose()
      return
    }
    if !AXIsProcessTrusted() {
      let prompt = NSAlert()
      prompt.messageText = "Follow the Codex model picker?"
      prompt.informativeText = """
        macOS Accessibility grants broad access to other apps. Sift uses it to read button labels and positions near the bottom of the frontmost Codex window. It doesn’t click buttons or capture the screen.

        Enable Sift Live in System Settings → Privacy & Security → Device Control and Data Access (called Accessibility on some versions of macOS), then return to Codex. Manual placement works without access.
        """
      prompt.addButton(withTitle: "Request Access")
      prompt.addButton(withTitle: "Keep Manual")
      guard prompt.runModal() == .alertFirstButtonReturn else { return }
      requestPickerAccess()
    }
    overlay.setFollowing(true)
    showRing.state = .on
    refreshPickerMenu()
  }

  private func requestPickerAccess() {
    let key = kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String
    _ = AXIsProcessTrustedWithOptions([key: true] as CFDictionary)
  }

  @objc func pointToPicker() {
    guard overlay.following, overlay.enabled, AXIsProcessTrusted() else { return }
    overlay.pointAtPicker()
    alert("Hold the pointer over the model name in Codex for four seconds. No click needed.")
  }
  @objc func resetRing() {
    overlay.reset()
    showRing.state = .on
  }

  @objc func report() {
    guard validRoot else {
      choose()
      return
    }
    let project = root
    let p = process(["report"])
    let output = Pipe()
    p.standardOutput = output
    p.terminationHandler = { [weak self] proc in
      let data = output.fileHandleForReading.readDataToEndOfFile()
      let path = String(decoding: data, as: UTF8.self).trimmingCharacters(in: .newlines)
      DispatchQueue.main.async {
        guard self?.root == project else { return }
        if proc.terminationStatus == 0 && !path.isEmpty {
          NSWorkspace.shared.open(URL(fileURLWithPath: path))
        } else {
          self?.hint.stringValue = "Could not build the report. Check access to the project."
        }
      }
    }
    do { try p.run() } catch { hint.stringValue = "Could not start the report." }
  }
  @objc func copyHandoff() {
    if !writeHandoff(.general) { alert("Could not copy the handoff instruction.") }
  }
  private func writeHandoff(_ board: NSPasteboard) -> Bool {
    board.clearContents()
    return board.setString(
      "In the current chat's project, save a concise handoff using codex-sift handoff --goal '...' --done '...' --file '...' --next '...'. Use ~/.local/bin/codex-sift if available. If Sift is unavailable, write the handoff here. Include verified progress, constraints and next steps. Omit secrets and raw logs.",
      forType: .string)
  }
  // Match the CLI's checkout identity for labels, reports and handoffs.
  static func checkout(for folder: URL) -> String {
    let original = folder.resolvingSymlinksInPath().standardizedFileURL
    var directory = original
    while true {
      if FileManager.default.fileExists(atPath: directory.appendingPathComponent(".git").path) {
        return directory.path
      }
      let parent = directory.deletingLastPathComponent()
      if directory.path == "/" || parent.path == directory.path { return original.path }
      directory = parent
    }
  }

  @objc func choose() {
    let picker = NSOpenPanel()
    picker.canChooseFiles = false
    picker.canChooseDirectories = true
    picker.prompt = "Watch project"
    if picker.runModal() == .OK, let folder = picker.url {
      let checkout = Self.checkout(for: folder)
      if root != checkout { overlay.close() }
      root = checkout
      recovery = MonitorRecovery()
      copyWhenReady = false
      start()
    }
  }
  @objc func quit() { NSApp.terminate(nil) }
  func applicationWillTerminate(_ notification: Notification) {
    quitting = true
    overlay.stop()
    stop()
  }
}
