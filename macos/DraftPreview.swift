import Foundation

struct DraftPreview: Decodable, Equatable, Sendable {
  struct Advice: Decodable, Equatable, Sendable {
    let setting: String?
    let why: String
  }
  let task: String?
  let complexity: String
  let recommendation: Advice

  var title: String {
    guard let task else { return "Draft · Unclassified" }
    return "Draft · " + task.capitalized + " · " + complexity.capitalized
  }

  // Run the bundled CLI off the main actor. Drafts never enter argv, the watcher
  // stream, project storage, or a web panel. Use a separate pipe for each request.
  static func evaluate(_ text: String) async -> DraftPreview? {
    guard let tool = Bundle.main.path(forResource: "codex-sift", ofType: nil),
      !text.isEmpty, text.utf8.count <= 8192, !Task.isCancelled
    else { return nil }
    let process = Process()
    process.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
    process.arguments = ["-I", tool, "preview", "--json"]
    process.currentDirectoryURL = FileManager.default.homeDirectoryForCurrentUser
    let input = Pipe()
    let output = Pipe()
    process.standardInput = input
    process.standardOutput = output
    process.standardError = FileHandle.nullDevice
    do {
      try process.run()
      try input.fileHandleForWriting.write(contentsOf: Data(text.utf8))
      try input.fileHandleForWriting.close()
      let data = output.fileHandleForReading.readDataToEndOfFile()
      process.waitUntilExit()
      guard process.terminationStatus == 0, !Task.isCancelled else { return nil }
      return try JSONDecoder().decode(Self.self, from: data)
    } catch {
      try? input.fileHandleForWriting.close()
      return nil
    }
  }
}

// Wait for three matching polls (~640 ms) before launching the helper.
// Retain only a process-randomized fingerprint between samples.
struct DraftGate {
  private(set) var fingerprint: Int?
  private var matches = 0

  mutating func ready(_ text: String?) -> Bool {
    let next = text?.hashValue
    if next != fingerprint {
      fingerprint = next
      matches = 0
    }
    guard next != nil else { return false }
    matches += 1
    return matches == 3
  }
}
