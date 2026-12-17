// Run with "swift macos/tools/MakeIcon.swift <new directory>.iconset".
// The Finder icon uses the same prompt and segmented ring as the live HUD.
import AppKit

func render(_ pixels: Int) -> Data {
  let bitmap = NSBitmapImageRep(
    bitmapDataPlanes: nil, pixelsWide: pixels, pixelsHigh: pixels, bitsPerSample: 8,
    samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB,
    bytesPerRow: 0, bitsPerPixel: 0)!
  NSGraphicsContext.saveGraphicsState()
  defer { NSGraphicsContext.restoreGraphicsState() }
  NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: bitmap)
  let scale = CGFloat(pixels) / 1024
  NSGraphicsContext.current!.cgContext.scaleBy(x: scale, y: scale)
  let small = pixels < 64
  let surface = NSBezierPath(
    roundedRect: NSRect(x: 100, y: 100, width: 824, height: 824), xRadius: 186, yRadius: 186)
  NSGraphicsContext.saveGraphicsState()
  let shadow = NSShadow()
  shadow.shadowBlurRadius = 26 * scale
  shadow.shadowOffset = NSSize(width: 0, height: -10 * scale)
  shadow.shadowColor = NSColor.black.withAlphaComponent(0.38)
  shadow.set()
  NSColor.black.setFill()
  surface.fill()
  NSGraphicsContext.restoreGraphicsState()
  let top = NSColor(srgbRed: 0.102, green: 0.17, blue: 0.188, alpha: 1)
  let bottom = NSColor(srgbRed: 0.024, green: 0.044, blue: 0.068, alpha: 1)
  NSGradient(starting: top, ending: bottom)!.draw(in: surface, angle: -75)
  surface.lineWidth = small ? 18 : 8
  NSColor.white.withAlphaComponent(0.16).setStroke()
  surface.stroke()

  let center = CGPoint(x: 512, y: 512)
  let green = NSColor(srgbRed: 0.404, green: 1, blue: 0.604, alpha: 1)
  let cyan = NSColor(srgbRed: 0.467, green: 0.851, blue: 1, alpha: 1)
  let track = NSColor(srgbRed: 0.21, green: 0.31, blue: 0.35, alpha: 1)
  let segments = small ? 4 : 40
  let step = 360.0 / CGFloat(segments)
  let gap: CGFloat = small ? 0 : 1.85
  for index in 0..<segments {
    let arc = NSBezierPath()
    let start = 90 - CGFloat(index) * step
    arc.appendArc(
      withCenter: center, radius: 307, startAngle: start - gap / 2,
      endAngle: start - step + gap / 2, clockwise: true)
    arc.lineWidth = small ? 62 : 44
    (index < segments * 3 / 4 ? green : track).setStroke()
    arc.stroke()
  }
  let prompt = NSBezierPath()
  prompt.move(to: CGPoint(x: 366, y: 635))
  prompt.line(to: CGPoint(x: 498, y: 518))
  prompt.line(to: CGPoint(x: 366, y: 401))
  prompt.lineWidth = small ? 83 : 69
  prompt.lineJoinStyle = .round
  prompt.lineCapStyle = .round
  green.setStroke()
  prompt.stroke()
  cyan.setFill()
  let cursor = NSRect(x: 516, y: 369, width: 169, height: small ? 80 : 65)
  NSBezierPath(roundedRect: cursor, xRadius: 12, yRadius: 12).fill()
  return bitmap.representation(using: .png, properties: [:])!
}

let target = URL(fileURLWithPath: CommandLine.arguments[1], isDirectory: true)
for size in [16, 32, 128, 256, 512] {
  for scale in 1...2 {
    let suffix = scale == 2 ? "@2x" : ""
    let name = "icon_\(size)x\(size)\(suffix).png"
    let file = target.appendingPathComponent(name)
    try render(size * scale).write(to: file, options: .withoutOverwriting)
  }
}
