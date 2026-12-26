import Foundation
#if canImport(Darwin)
import Darwin
#elseif canImport(Glibc)
import Glibc
#endif

public enum CaptureError: Error, Equatable {
    case invalidID
    case invalidDate
    case invalidClient
    case invalidURL
    case missingAttachments
    case invalidAttachmentName(String)
    case duplicateAttachmentName(String)
    case invalidAttachmentMetadata
    case notRegularFile
    case manifestTooLarge
}

/// Keep this identity with the queued capture; retries must reuse it.
public struct CaptureIdentity {
    public let id: String
    public let createdAt: String
    public let folderName: String

    public init(id: String, createdAt: Date) throws {
        guard id.utf8.count == 8,
              id.utf8.allSatisfy({ (48...57).contains($0) || (97...102).contains($0) }) else {
            throw CaptureError.invalidID
        }
        guard createdAt.timeIntervalSince1970.isFinite else {
            throw CaptureError.invalidDate
        }
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime]
        formatter.timeZone = TimeZone(secondsFromGMT: 0)
        let seconds = Date(timeIntervalSince1970: floor(createdAt.timeIntervalSince1970))
        let timestamp = formatter.string(from: seconds)
        guard timestamp.range(of: #"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$"#,
                              options: .regularExpression) != nil,
              timestamp.prefix(4) != "0000" else { throw CaptureError.invalidDate }
        self.id = id
        self.createdAt = timestamp
        self.folderName = timestamp.replacingOccurrences(of: "-", with: "")
            .replacingOccurrences(of: ":", with: "") + "-" + id
    }

    /// The uploader must check the inbox and processed records for collisions.
    public static func generate(createdAt: Date = Date()) throws -> CaptureIdentity {
        try CaptureIdentity(id: String(format: "%08x", UInt32.random(in: .min ... .max)),
                            createdAt: createdAt)
    }
}

public struct ClientInfo: Encodable {
    public let name: String
    public let version: String
    public let platform: String

    public init(name: String, version: String, platform: String = "ios") throws {
        guard !name.isEmpty, !version.isEmpty, !platform.isEmpty else {
            throw CaptureError.invalidClient
        }
        self.name = name
        self.version = version
        self.platform = platform
    }
}

public enum CaptureContent {
    case url(String)
    case text(String)
    case file
}

/// The version-one wire manifest. Its bytes are deterministic for the same input.
public struct CaptureManifest: Encodable {
    public let identity: CaptureIdentity
    public let client: ClientInfo
    public let content: CaptureContent
    public let files: [CaptureAttachment]
    public let note: String?
    public let sourceApp: String?

    public init(identity: CaptureIdentity, client: ClientInfo, content: CaptureContent,
                files: [CaptureAttachment] = [], note: String? = nil,
                sourceApp: String? = nil) throws {
        // Mirror the protocol's URL pattern, and require a parsed host as the processor does.
        if case let .url(url) = content {
            let pattern = #"^https?://(?:[^\s/?#@]+@)?(?:\[[0-9a-fA-F:.]+\]|[^\s/?#:@\[\]]+)(?::[0-9]+)?(?:[/?#]\S*)?$"#
            // Python's regex additionally treats U+001C...U+001F as whitespace.
            guard !url.unicodeScalars.contains(where: { (0x1c...0x1f).contains($0.value) }),
                  url.range(of: pattern, options: .regularExpression) == url.startIndex..<url.endIndex,
                  let components = URLComponents(string: url),
                  let host = components.host, !host.isEmpty else {
                throw CaptureError.invalidURL
            }

            // Foundation can parse malformed bracketed hosts that Python's urlsplit
            // rejects. The protocol pattern permits only IPv6 in brackets.
            let authority = url.unicodeScalars.dropFirst(url.hasPrefix("https://") ? 8 : 7)
                .prefix { $0 != "/" && $0 != "?" && $0 != "#" }
            let parts = authority.split(separator: "@", omittingEmptySubsequences: false)
            // Raw brackets are not valid in userinfo; percent-encoded brackets are.
            if parts.count == 2, parts[0].contains(where: { $0 == "[" || $0 == "]" }) {
                throw CaptureError.invalidURL
            }
            if let hostPort = parts.last, hostPort.first == "[" {
                let literal = String(hostPort.dropFirst().prefix { $0 != "]" })
                var address = in6_addr()
                guard literal.withCString({ inet_pton(AF_INET6, $0, &address) }) == 1 else {
                    throw CaptureError.invalidURL
                }
            }
        }
        if case .file = content, files.isEmpty { throw CaptureError.missingAttachments }
        var seen = Set<String>()
        for file in files {
            guard seen.insert(AttachmentNames.caseKey(file.name)).inserted else {
                throw CaptureError.duplicateAttachmentName(file.name)
            }
        }
        self.identity = identity
        self.client = client
        self.content = content
        self.files = files
        self.note = note
        self.sourceApp = sourceApp
    }

    private enum CodingKeys: String, CodingKey {
        case schemaVersion = "schema_version", id, createdAt = "created_at"
        case client, kind, url, text, note, sourceApp = "source_app", files
    }

    public func encode(to encoder: Encoder) throws {
        var values = encoder.container(keyedBy: CodingKeys.self)
        try values.encode(1, forKey: .schemaVersion)
        try values.encode(identity.id, forKey: .id)
        try values.encode(identity.createdAt, forKey: .createdAt)
        try values.encode(client, forKey: .client)
        switch content {
        case let .url(url):
            try values.encode("url", forKey: .kind)
            try values.encode(url, forKey: .url)
        case let .text(text):
            try values.encode("text", forKey: .kind)
            try values.encode(text, forKey: .text)
        case .file:
            try values.encode("file", forKey: .kind)
        }
        try values.encodeIfPresent(note, forKey: .note)
        try values.encodeIfPresent(sourceApp, forKey: .sourceApp)
        try values.encode(files, forKey: .files)
    }

    /// UTF-8 JSON with stable key order, suitable for saving as capture.json.
    public func jsonData() throws -> Data {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
        var data = try encoder.encode(self)
        data.append(0x0a)
        guard data.count <= 1_000_000 else { throw CaptureError.manifestTooLarge }
        return data
    }
}
