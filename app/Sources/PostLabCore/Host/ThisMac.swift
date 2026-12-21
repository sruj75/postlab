import Darwin
import Foundation

/// "This Mac" in the Host menu (SPEC-app-host).
public enum ThisMac {
    /// e.g. "Apple M2".
    public static var chip: String {
        var size = 0
        guard sysctlbyname("machdep.cpu.brand_string", nil, &size, nil, 0) == 0, size > 1 else { return "Mac" }
        var buf = [CChar](repeating: 0, count: size)
        guard sysctlbyname("machdep.cpu.brand_string", &buf, &size, nil, 0) == 0 else { return "Mac" }
        return String(decoding: buf.prefix { $0 != 0 }.map(UInt8.init), as: UTF8.self)
    }

    public static var memoryGB: Double { Double(ProcessInfo.processInfo.physicalMemory) / 1_073_741_824 }
}
