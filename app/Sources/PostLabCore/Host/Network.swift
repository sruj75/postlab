import Darwin
import Foundation

/// This Mac's IPv4 addresses, and which one is its Tailscale address (SPEC-app-host: Pairing).
public enum Network {
    public struct Interface: Equatable, Sendable {
        public let name: String
        public let address: String
        public init(name: String, address: String) {
            self.name = name
            self.address = address
        }
    }

    /// Tailscale hands out addresses from the CGNAT range 100.64.0.0/10.
    public static func isTailscale(_ ip: String) -> Bool {
        var addr = in_addr()
        guard inet_pton(AF_INET, ip, &addr) == 1 else { return false }
        let value = UInt32(bigEndian: addr.s_addr)
        return value & 0xFFC0_0000 == 0x6440_0000
    }

    public static func tailscaleAddress(in interfaces: [Interface]) -> String? {
        interfaces.first { isTailscale($0.address) }?.address
    }

    public static func interfaces() -> [Interface] {
        var head: UnsafeMutablePointer<ifaddrs>?
        guard getifaddrs(&head) == 0, let first = head else { return [] }
        defer { freeifaddrs(head) }
        var out: [Interface] = []
        for ptr in sequence(first: first, next: { $0.pointee.ifa_next }) {
            guard let sa = ptr.pointee.ifa_addr, sa.pointee.sa_family == UInt8(AF_INET) else { continue }
            var buf = [CChar](repeating: 0, count: Int(INET_ADDRSTRLEN))
            let ok = sa.withMemoryRebound(to: sockaddr_in.self, capacity: 1) { sin in
                var a = sin.pointee.sin_addr
                return inet_ntop(AF_INET, &a, &buf, socklen_t(buf.count)) != nil
            }
            if ok {
                out.append(Interface(name: String(cString: ptr.pointee.ifa_name),
                                     address: String(decoding: buf.prefix { $0 != 0 }.map(UInt8.init), as: UTF8.self)))
            }
        }
        return out
    }
}
