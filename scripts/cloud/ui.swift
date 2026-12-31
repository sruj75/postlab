// Reads PostLab's window and presses its buttons through macOS Accessibility. It never moves the mouse, takes no
// screenshots, and looks at no other app. Built and used by people.sh.
//
//   ui trusted [ask]        may it? (ask: let macOS show its question)
//   ui read                 every line in the window
//   ui page NAME            one of the pages on the left
//   ui press NAME           the button, switch or choice with that name
//   ui set FIELD VALUE      type into a field
//   ui slide NAME VALUE     move a slider there
//   ui wait TEXT SECONDS    until the window shows TEXT
//   ui value NAME           the line after NAME ("Steps done" -> 12)
//   ui watch FILE           write down every change, with the time; also power, Wi-Fi and sleep
import AppKit
import ApplicationServices
import CoreWLAN
import IOKit.ps

func fail(_ text: String) -> Never {
  FileHandle.standardError.write("ui: \(text)\n".data(using: .utf8)!)
  exit(1)
}
setvbuf(stdout, nil, _IOLBF, 0)
let args = Array(CommandLine.arguments.dropFirst())
let id = ProcessInfo.processInfo.environment["POSTLAB_BUNDLE_ID"] ?? "com.srujan.postlab.check"

func get(_ e: AXUIElement, _ name: String) -> CFTypeRef? {
  var value: CFTypeRef?
  return AXUIElementCopyAttributeValue(e, name as CFString, &value) == .success ? value : nil
}

/// All that's needed of one element in a single question: while the Mac trains, each question is slow.
let wanted = ["AXRole", "AXTitle", "AXDescription", "AXValue", "AXEnabled", "AXChildren"]
func getAll(_ e: AXUIElement) -> [CFTypeRef?] {
  var values: CFArray?
  guard AXUIElementCopyMultipleAttributeValues(e, wanted as CFArray, AXCopyMultipleAttributeOptions(), &values) == .success,
    let list = values as? [CFTypeRef], list.count == wanted.count
  else { return wanted.map { _ in nil } }
  // What an element doesn't have comes back as an error value.
  return list.map { CFGetTypeID($0) == AXValueGetTypeID() && AXValueGetType($0 as! AXValue) == .axError ? nil : $0 }
}
func asText(_ value: CFTypeRef?) -> String {
  if let s = value as? String { return s }
  if let n = value as? NSNumber { return n.stringValue }
  return ""
}

func app() -> AXUIElement? {
  guard let running = NSRunningApplication.runningApplications(withBundleIdentifier: id).first else { return nil }
  let e = AXUIElementCreateApplication(running.processIdentifier)
  AXUIElementSetMessagingTimeout(e, 5)
  AXUIElementSetAttributeValue(e, "AXManualAccessibility" as CFString, kCFBooleanTrue)
  return e
}

struct Item {
  let element: AXUIElement, role: String, name: String, value: String, enabled: Bool
  var line: String {
    switch role {
    case "AXButton": return name.isEmpty ? "" : "[\(name)]" + (enabled ? "" : " (off)")
    case "AXCheckBox", "AXSwitch": return "[\(name)] " + (value == "1" ? "ON" : "OFF")
    case "AXPopUpButton", "AXTextField", "AXTextArea": return "\(name): \(value)"
    case "AXHeading": return "" // its text comes as AXStaticText
    case "AXStaticText": return value
    case "AXImage": return name // the dial: "Step 3 of 12"
    default: return ""
    }
  }
}

/// Only the page itself (inside AXWebArea), in reading order.
func items() -> [Item] {
  guard let app = app() else { return [] }
  var found: [Item] = []
  func walk(_ e: AXUIElement, _ inPage: Bool, _ depth: Int) {
    if depth > 60 { return }
    let all = getAll(e)
    let role = asText(all[0])
    let inPage = inPage || role == "AXWebArea"
    if inPage {
      let title = asText(all[1])
      found.append(Item(element: e, role: role, name: title.isEmpty ? asText(all[2]) : title, value: asText(all[3]), enabled: (all[4] as? Bool) ?? true))
      if role == "AXButton" || role == "AXCheckBox" { return }
    }
    for child in (all[5] as? [AXUIElement]) ?? [] { walk(child, inPage, depth + 1) }
  }
  // Its children leave out a window on another desktop (Space); the main window is always there.
  var windows = (get(app, "AXWindows") as? [AXUIElement]) ?? []
  if let main = get(app, "AXMainWindow") { windows.append(main as! AXUIElement) }
  var seen: [AXUIElement] = []
  for window in windows where !seen.contains(where: { CFEqual($0, window) }) {
    seen.append(window)
    walk(window, false, 0)
  }
  return found
}
func lines() -> [String] { items().map(\.line).filter { !$0.isEmpty } }

func stamp() -> String {
  let f = DateFormatter()
  f.dateFormat = "HH:mm:ss"
  return f.string(from: Date())
}
func power() -> String {
  guard let info = IOPSCopyPowerSourcesInfo()?.takeRetainedValue() else { return "?" }
  return (IOPSGetProvidingPowerSourceType(info)?.takeUnretainedValue() as String?) ?? "?"
}
func wifi() -> String {
  guard let on = CWWiFiClient.shared().interface()?.powerOn() else { return "none" }
  return on ? "on" : "off"
}

if args.first == "trusted" {
  let ask = args.count > 1
  let options = ["AXTrustedCheckOptionPrompt": ask] as CFDictionary
  exit(AXIsProcessTrustedWithOptions(options) ? 0 : 1)
}
if args.first == "power" { print(power()); exit(0) }
guard AXIsProcessTrusted() else { fail("no Accessibility permission for the app this terminal runs in") }

switch args.first {
case "read":
  let all = lines()
  if all.isEmpty { fail("PostLab isn't open, or its window is closed") }
  all.forEach { print($0) }
case "page" where args.count == 2:
  // They come first, and may carry a badge: "Share On". Never the switch "Share this Mac".
  let pages = items().prefix { $0.role != "AXHeading" }.filter { $0.role == "AXButton" }
  guard let item = pages.first(where: { $0.name == args[1] || $0.name.hasPrefix(args[1] + " ") }) else { fail("no page “\(args[1])”") }
  if AXUIElementPerformAction(item.element, kAXPressAction as CFString) != .success { fail("“\(item.name)” didn't open") }
case "press" where args.count == 2:
  let pressable = items().filter { ["AXButton", "AXCheckBox", "AXSwitch", "AXDisclosureTriangle"].contains($0.role) }
  // The last one: a dialog comes after the page behind it.
  guard let item = pressable.last(where: { $0.name == args[1] }) ?? pressable.last(where: { $0.name.hasPrefix(args[1]) })
  else { fail("no button “\(args[1])”") }
  if !item.enabled { fail("“\(item.name)” can't be pressed now") }
  let result = AXUIElementPerformAction(item.element, kAXPressAction as CFString)
  if result != .success { fail("pressing “\(item.name)” failed (\(result.rawValue))") }
  print("pressed “\(item.name)”")
case "set" where args.count == 3:
  guard let item = items().last(where: { ["AXTextField", "AXTextArea"].contains($0.role) && $0.name.hasPrefix(args[1]) })
  else { fail("no field “\(args[1])”") }
  AXUIElementSetAttributeValue(item.element, kAXFocusedAttribute as CFString, kCFBooleanTrue)
  let result = AXUIElementSetAttributeValue(item.element, kAXValueAttribute as CFString, args[2] as CFString)
  if result != .success { fail("typing into “\(item.name)” failed (\(result.rawValue))") }
  AXUIElementSetAttributeValue(item.element, kAXFocusedAttribute as CFString, kCFBooleanFalse)
  print("set “\(item.name)”")
case "slide" where args.count == 3:
  guard let item = items().last(where: { $0.role == "AXSlider" && $0.name.hasPrefix(args[1]) }), let goal = Double(args[2])
  else { fail("no slider “\(args[1])”") }
  func at() -> Double {
    var value: CFTypeRef?
    AXUIElementCopyAttributeValue(item.element, kAXValueAttribute as CFString, &value)
    return (value as? NSNumber)?.doubleValue ?? Double(value as? String ?? "") ?? .nan
  }
  for _ in 0..<100 where at() != goal {
    AXUIElementPerformAction(item.element, (at() > goal ? kAXDecrementAction : kAXIncrementAction) as CFString)
    Thread.sleep(forTimeInterval: 0.1)
  }
  if at() != goal { fail("“\(item.name)” stays at \(at())") }
  print("slid “\(args[1])” to \(args[2])")
case "wait" where args.count == 3:
  let end = Date().addingTimeInterval(Double(args[2]) ?? 60)
  repeat {
    let all = lines()
    if let line = all.first(where: { $0.contains(args[1]) }) { print("\(stamp()) \(line)"); exit(0) }
    // A sentence with a number in it can come in pieces: "1", "connection". macOS 15 leaves out the
    // space between them (seen 2026-12-30).
    let solid = { (text: String) in text.filter { !$0.isWhitespace } }
    if solid(all.joined()).contains(solid(args[1])) { print("\(stamp()) \(args[1])"); exit(0) }
    Thread.sleep(forTimeInterval: 1)
  } while Date() < end
  fail("“\(args[1])” didn't show up in \(args[2]) s")
case "value" where args.count == 2:
  let all = lines()
  guard let at = all.firstIndex(of: args[1]), at + 1 < all.count else { fail("no “\(args[1])” in the window") }
  print(all[at + 1])
case "watch" where args.count == 2:
  FileManager.default.createFile(atPath: args[1], contents: nil)
  guard let file = FileHandle(forWritingAtPath: args[1]) else { fail("can't write \(args[1])") }
  func note(_ s: String) { file.write("\(stamp()) \(s)\n".data(using: .utf8)!) }
  // Clocks and "5 s ago" change all the time and say nothing.
  let noise = try! NSRegularExpression(pattern: #"\bago$|^just now$|· \d+:\d\d$|^\d+:\d\d$|^about .* (seconds|minutes?)$|tok/s$"#)
  var before: [String] = [], was = ("", ""), last = Date()
  while true {
    let gap = Date().timeIntervalSince(last)
    if gap > 20 { note("-- this Mac slept or stood still for \(Int(gap)) s") }
    last = Date()
    let now = (power(), wifi())
    if now.0 != was.0 { note("-- power: \(now.0)") }
    if now.1 != was.1 { note("-- Wi-Fi: \(now.1)") }
    was = now
    let page = lines()
    if page != before {
      let old = Set(before)
      for line in page where !old.contains(line) {
        if noise.firstMatch(in: line, range: NSRange(line.startIndex..., in: line)) == nil { note(line) }
      }
      if page.isEmpty { note("-- PostLab's window is closed") }
      before = page
    }
    Thread.sleep(forTimeInterval: 1)
  }
default:
  fail("see the top of ui.swift for what it can do")
}
