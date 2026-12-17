import Cocoa
import SwiftUI

enum Terminal {
  static func rgb(_ red: Int, _ green: Int, _ blue: Int) -> NSColor {
    NSColor(
      srgbRed: CGFloat(red) / 255, green: CGFloat(green) / 255, blue: CGFloat(blue) / 255, alpha: 1)
  }
  static let base = rgb(11, 16, 20)
  static let cursor = rgb(103, 255, 154)
  static let amber = rgb(255, 195, 102)
  static let red = rgb(255, 118, 109)
  static let slate = rgb(156, 174, 185)
  static let ink = rgb(231, 237, 242)
  static let prompt = Color(nsColor: cursor)
  static let text = Color(nsColor: ink)
  static let cyan = Color(nsColor: rgb(119, 217, 255))
  static let chrome = Color(nsColor: rgb(18, 26, 33))
  static let edge = Color(nsColor: rgb(45, 60, 70))

  static func font(_ size: CGFloat, _ weight: Font.Weight = .regular) -> Font {
    .system(size: size, weight: weight, design: .monospaced)
  }

  static var rule: some View {
    Rectangle().fill(edge).frame(height: 1).accessibilityHidden(true)
  }
}

private let muted = Color(nsColor: Terminal.slate)

struct HUDReading {
  let data: [String: Any]
  let project: String
  var pct: Double? {
    guard let n = (data["pct"] as? NSNumber)?.doubleValue, n.isFinite, n >= 0 else { return nil }
    return n
  }
  var isHistorical: Bool { reason == "stale" || data["stale"] as? Bool == true }
  var fraction: Double { min(1, (pct ?? 0) / 100) }
  var percentLabel: String {
    guard let pct else { return "—" }
    if pct > 100 { return "100+" }
    // Don't turn a rounded number orange or red before the real threshold.
    return String(Int(pct))
  }
  var contextTotal: String? {
    guard pct != nil, let used = data["input"] as? Int, used >= 0,
      let window = data["window"] as? Int, window > 0
    else { return nil }
    return "\(used.formatted()) / \(window.formatted()) tokens"
  }
  var remaining: String? {
    guard contextTotal != nil, let used = data["input"] as? Int,
      let window = data["window"] as? Int
    else { return nil }
    if used > window { return "Over limit" }
    return "\(max(0, window - used).formatted()) left"
  }
  var needsAttention: Bool { !isHistorical && (level > 0 || (pct ?? 0) >= 80) }
  var badge: String {
    if isHistorical { return "Last reading" }
    if reason == "offline" { return "Offline" }
    if reason == "missing" { return "Waiting for activity" }
    if pct == nil && level == 0 { return "Waiting for usage" }
    return state
  }
  var badgeSymbol: String {
    if isHistorical { return "clock" }
    if reason == "offline" { return "bolt.slash" }
    if needsAttention { return "exclamationmark.triangle.fill" }
    if pct == nil { return "circle.dotted" }
    return active ? "checkmark.circle.fill" : "pause.circle"
  }
  var level: Int { data["level"] as? Int ?? 0 }
  var active: Bool { data["active"] as? Bool ?? false }
  var reason: String { data["reason"] as? String ?? "missing" }
  var advice: String { data["advice"] as? String ?? "" }
  var state: String {
    switch reason {
    case "stale": return "Last reading"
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
    if isHistorical || reason == "offline" || reason == "missing" {
      return Terminal.slate
    }
    if level >= 2 || (pct ?? 0) >= 90 {
      return Terminal.red
    }
    if needsAttention {
      return Terminal.amber
    }
    if pct == nil { return Terminal.slate }
    return Terminal.cursor
  }
  var showTip: Bool {
    !advice.isEmpty
      && (level > 0 || ["missing", "offline", "stale", "recheck", "unverified"].contains(reason))
  }
  var testValue: String {
    let tested = data["tests"] as? String ?? "Unknown"
    if data["progress"] as? String == "Check failed" { return "Failed" }
    if data["progress"] as? String == "Recheck after edits" { return "Recheck" }
    if tested == "Unknown" { return "—" }
    let first = tested.components(separatedBy: " · ").first ?? tested
    return first.hasSuffix(" passed") ? String(first.dropLast(7)) : first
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
  var suggestion: [String: Any]? {
    isHistorical || reason == "offline" ? nil : data["recommendation"] as? [String: Any]
  }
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
      Label("Focused " + draft.title.lowercased(), systemImage: "pencil").font(
        Terminal.font(12, .medium))
      if let setting = draft.recommendation.setting {
        Text(setting).font(Terminal.font(13, .semibold)).foregroundStyle(Terminal.cyan)
      }
      Text(draft.recommendation.why).foregroundStyle(muted)
    }
    .fixedSize(horizontal: false, vertical: true)
    .frame(maxWidth: .infinity, alignment: .leading)
    .padding(.leading, 10)
    .overlay(alignment: .leading) { Rectangle().fill(Terminal.cyan).frame(width: 2) }
    .accessibilityElement(children: .combine)
  }
}

private struct ContextGauge: View {
  let reading: HUDReading
  var body: some View {
    ZStack {
      // Forty segments with a partially filled final segment preserve the exact value.
      Canvas { context, size in
        let radius = min(size.width, size.height) / 2 - 3
        let frame = CGRect(origin: .zero, size: size).insetBy(dx: 3, dy: 3)
        let step = 2 * CGFloat.pi * radius / 40
        let style = StrokeStyle(lineWidth: 5, dash: [step - 1.1, 1.1])
        let path = Path(ellipseIn: frame)
        context.stroke(path, with: .color(Terminal.edge), style: style)
        if reading.fraction > 0 {
          context.stroke(
            path.trimmedPath(from: 0, to: reading.fraction),
            with: .color(Color(nsColor: reading.accent)), style: style)
        }
      }
      .rotationEffect(.degrees(-90))
      VStack(spacing: -1) {
        HStack(alignment: .firstTextBaseline, spacing: 0) {
          Text(reading.percentLabel).font(
            Terminal.font(reading.percentLabel.count > 2 ? 16 : 19, .bold))
          if let pct = reading.pct, pct <= 100 {
            Text("%").font(Terminal.font(11, .semibold))
          }
        }
        if reading.pct != nil {
          Text("USED").font(Terminal.font(9, .medium)).tracking(0.6).foregroundStyle(muted)
        }
      }
    }
    .frame(width: 68, height: 68)
    .accessibilityElement(children: .ignore)
    .accessibilityLabel("Context used")
    .accessibilityValue(reading.pct == nil ? "Unknown" : reading.percent("pct"))
    .help("Latest input as a share of the context window. Subscription limits are separate.")
  }
}

private struct HUDButton: ButtonStyle {
  @State private var hovered = false
  func makeBody(configuration: Configuration) -> some View {
    configuration.label
      .foregroundStyle(configuration.isPressed || hovered ? Terminal.prompt : Terminal.text)
      .background(
        Terminal.prompt.opacity(configuration.isPressed ? 0.18 : hovered ? 0.09 : 0),
        in: RoundedRectangle(cornerRadius: 4)
      )
      .contentShape(Rectangle())
      .onHover { hovered = $0 }
  }
}

struct PanelBody: View {
  let reading: HUDReading
  let draft: DraftPreview?
  let expanded: Bool
  let pinned: Bool
  let canPin: Bool
  let maxHeight: CGFloat
  let toggle: () -> Void
  let reconnect: () -> Void
  let pin: () -> Void
  let report: () -> Void
  let copy: () -> Bool
  let close: () -> Void
  @State private var copied: Bool?
  @State private var feedback: Task<Void, Never>?

  var tone: Color { Color(nsColor: reading.accent) }
  var title: some View {
    HStack(spacing: 6) {
      HStack(alignment: .firstTextBaseline, spacing: 5) {
        Text(">_").foregroundStyle(Terminal.prompt).accessibilityHidden(true)
        Text("sift").foregroundStyle(Terminal.text)
      }
      .font(Terminal.font(14, .bold))
      .fixedSize()
      Text("/").foregroundStyle(muted)
      Text(reading.project.isEmpty ? "No project" : reading.project)
        .lineLimit(1).truncationMode(.middle).foregroundStyle(Terminal.cyan)
        .help("Watching the latest Codex activity in " + reading.project)
      Spacer(minLength: 0)
      if canPin {
        Button(action: pin) {
          Image(systemName: pinned ? "pin.fill" : "pin").frame(width: 24, height: 24)
            .foregroundStyle(pinned ? Terminal.prompt : muted)
        }
        .help(pinned ? "Unpin HUD" : "Keep open while typing in Codex")
        .accessibilityLabel(pinned ? "Unpin HUD" : "Pin HUD")
      }
      Button(action: close) {
        Image(systemName: "xmark").frame(width: 24, height: 24)
      }.help("Close HUD").accessibilityLabel("Close HUD")
    }
  }

  func stat(_ label: String, _ value: String, symbol: String? = nil) -> some View {
    VStack(alignment: .leading, spacing: 3) {
      Text(label.uppercased()).font(Terminal.font(10, .medium)).tracking(0.35).foregroundStyle(
        muted)
      HStack(spacing: 3) {
        Text(value).lineLimit(1).minimumScaleFactor(0.75)
        if let symbol {
          Image(systemName: symbol).font(.system(size: 10, weight: .bold))
            .foregroundStyle(
              Color(
                nsColor: symbol == "checkmark"
                  ? Terminal.cursor : symbol == "clock" ? Terminal.amber : Terminal.red))
        }
      }.font(Terminal.font(14, .semibold))
    }
    .frame(maxWidth: .infinity, alignment: .leading)
    .accessibilityElement(children: .combine)
  }

  func detail(_ name: String, _ value: String) -> some View {
    HStack(spacing: 8) {
      Text(name).foregroundStyle(muted)
      Spacer(minLength: 0)
      Text(value).lineLimit(1).truncationMode(.middle).help(value)
    }.accessibilityElement(children: .combine)
  }

  var summary: some View {
    HStack(spacing: 14) {
      ContextGauge(reading: reading)
      VStack(alignment: .leading, spacing: 4) {
        HStack(spacing: 6) {
          Image(systemName: reading.badgeSymbol)
          Text(reading.badge.uppercased()).tracking(0.45).lineLimit(1).minimumScaleFactor(0.85)
        }.font(Terminal.font(11, .semibold)).foregroundStyle(tone)
        Text(reading.remaining ?? "No context data")
          .font(Terminal.font(19, .semibold))
          .minimumScaleFactor(0.76).lineLimit(1)
        Text(
          reading.contextTotal
            ?? (reading.reason == "offline" ? "Monitor disconnected" : "Waiting for a request")
        )
        .font(Terminal.font(11)).foregroundStyle(muted)
        .lineLimit(1).minimumScaleFactor(0.82)
      }
    }
  }

  @ViewBuilder var guidance: some View {
    if reading.showTip {
      Text(reading.advice).foregroundStyle(tone)
        .fixedSize(horizontal: false, vertical: true)
    }
    if let draft {
      DraftCard(draft: draft)
    } else if let rec = reading.suggestion {
      if let setting = reading.suggestedSetting {
        Label(setting, systemImage: "arrow.turn.down.right").font(Terminal.font(12, .medium))
          .foregroundStyle(Terminal.cyan).fixedSize(horizontal: false, vertical: true)
          .help(rec["why"] as? String ?? "Suggestion only")
      }
      if expanded {
        if let why = rec["why"] as? String {
          Text(why).foregroundStyle(muted).fixedSize(horizontal: false, vertical: true)
        }
        if let fresh = rec["fresh_start"] as? String {
          Text("New chat · " + fresh).fixedSize(horizontal: false, vertical: true)
        }
      }
    }
  }

  var details: some View {
    VStack(spacing: 7) {
      detail("Latest input", reading.count("input"))
      detail("Window", reading.count("window"))
      detail("Task", reading.task).help(reading.data["task_reason"] as? String ?? "")
      if let complexity = reading.data["complexity"] as? String {
        detail("Scope", complexity.capitalized)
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

  var metrics: some View {
    VStack(alignment: .leading, spacing: 12) {
      summary
      if reading.pct != nil || (reading.data["calls"] as? Int ?? 0) > 0 {
        Terminal.rule
        HStack(spacing: 12) {
          stat("Cache reuse", reading.percent("cache"))
          Rectangle().fill(Terminal.edge).frame(width: 1, height: 29)
          stat("Retries", reading.count("retries"))
          Rectangle().fill(Terminal.edge).frame(width: 1, height: 29)
          stat("Tests", reading.testValue, symbol: reading.checkSymbol)
            .help(reading.data["tests"] as? String ?? "No check observed")
        }
      }
      guidance
      if expanded && reading.reason != "offline" {
        Terminal.rule
        details
      }
    }
    .padding(.horizontal, 16).padding(.vertical, 12)
    .frame(maxWidth: .infinity, alignment: .leading)
    .fixedSize(horizontal: false, vertical: true)
  }

  func copyPrompt() {
    feedback?.cancel()
    copied = copy()
    feedback = Task { @MainActor in
      try? await Task.sleep(nanoseconds: 2_000_000_000)
      if !Task.isCancelled { copied = nil }
    }
  }

  var footer: some View {
    HStack(spacing: 2) {
      if reading.reason == "offline" {
        Button(action: reconnect) {
          Label("Retry", systemImage: "arrow.clockwise")
            .padding(.horizontal, 7).frame(height: 28)
        }.help("Restart the local monitor")
      } else {
        Button(action: toggle) {
          Label(
            expanded ? "Less" : "Details", systemImage: expanded ? "chevron.up" : "chevron.down"
          )
          .padding(.horizontal, 7).frame(height: 28)
        }
      }
      Spacer(minLength: 0)
      Button(action: copyPrompt) {
        Label(
          copied == true ? "Copied" : copied == false ? "Retry" : "Handoff",
          systemImage: copied == true ? "checkmark" : "doc.on.doc"
        )
        .foregroundStyle(
          copied == true ? Terminal.prompt : (reading.pct ?? 0) >= 80 ? tone : Terminal.text
        )
        .padding(.horizontal, 7).frame(height: 28)
      }
      .help("Copy a handoff instruction to paste into your current chat")
      .accessibilityLabel(copied == true ? "Instruction copied" : "Copy handoff instruction")
      Spacer(minLength: 0)
      Button(action: report) {
        Label("Report", systemImage: "arrow.up.right")
          .padding(.horizontal, 7).frame(height: 28)
      }.help("Open the local context report")
    }
    .font(Terminal.font(11.5, .medium)).padding(.horizontal, 7).padding(.vertical, 5)
  }

  var body: some View {
    VStack(spacing: 0) {
      title.padding(.leading, 15).padding(.trailing, 9).frame(height: 36).background(
        Terminal.chrome)
      Terminal.rule
      ViewThatFits(in: .vertical) {
        metrics
        ScrollView { metrics }.frame(height: max(70, maxHeight - 76))
      }
      .frame(maxHeight: max(70, maxHeight - 76))
      Terminal.rule
      footer.background(Terminal.chrome)
    }
    .font(Terminal.font(12)).buttonStyle(HUDButton())
    .foregroundStyle(Terminal.text).frame(width: 312).fixedSize(horizontal: false, vertical: true)
    .background(Color(nsColor: Terminal.base))
    .clipShape(RoundedRectangle(cornerRadius: 9, style: .continuous))
    .overlay(
      RoundedRectangle(cornerRadius: 9, style: .continuous)
        .strokeBorder(Color(nsColor: Terminal.rgb(61, 80, 90)))
    )
    .environment(\.colorScheme, .dark)
    .onDisappear {
      feedback?.cancel()
      copied = nil
    }
  }
}
