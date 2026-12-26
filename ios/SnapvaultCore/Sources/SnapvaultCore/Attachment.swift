import Foundation
import Crypto
#if canImport(Darwin)
import Darwin
#elseif canImport(Glibc)
import Glibc
#endif

/// File basenames in the capture protocol, and deterministic collision resolution.
public enum AttachmentNames {
    private static let reserved: Set<String> = ["capture.json", "ready", "error.md"]
    private static let separators = CharacterSet(charactersIn: "/\\")
    private static let permitted = CharacterSet.alphanumerics.union(CharacterSet(charactersIn: "._-"))
    private static let trimmed = CharacterSet(charactersIn: "._")

    /// Use Unicode case folding for collision checks, with explicit compatibility
    /// mappings for Cyrillic variants that Foundation may leave distinct even though
    /// the Python processor's casefold treats them as equivalent.
    static func caseKey(_ name: String) -> String {
        var compatible = String.UnicodeScalarView()
        for scalar in name.unicodeScalars {
            switch scalar.value {
            case 0x1c80: compatible.append("\u{0432}")
            case 0x1c81: compatible.append("\u{0434}")
            case 0x1c82: compatible.append("\u{043e}")
            case 0x1c83: compatible.append("\u{0441}")
            case 0x1c84, 0x1c85: compatible.append("\u{0442}")
            case 0x1c86: compatible.append("\u{044a}")
            case 0x1c87: compatible.append("\u{0463}")
            case 0x1c88: compatible.append("\u{a64b}")
            default: compatible.append(scalar)
            }
        }
        return String(compatible).folding(options: [.caseInsensitive],
                                          locale: Locale(identifier: "en_US_POSIX"))
    }

    public static func isValid(_ name: String) -> Bool {
        !name.isEmpty && name != "." && name != ".." && name.utf8.count <= 255
            && !reserved.contains(caseKey(name))
            && !name.unicodeScalars.contains {
                separators.contains($0) || CharacterSet.controlCharacters.contains($0)
            }
    }

    /// Keep names below 200 bytes to leave space for numeric collision suffixes.
    public static func sanitize(_ raw: String) -> String {
        var name = raw.unicodeScalars.map { permitted.contains($0) ? String($0) : "_" }
            .joined().trimmingCharacters(in: trimmed)
        if name.isEmpty { name = "file" }
        if reserved.contains(caseKey(name)) { name = "_" + name }
        if name.utf8.count <= 200 { return name }
        let (base, ext) = split(name)
        let shortened = clamp(base, maxBytes: 200 - ext.utf8.count)
            .trimmingCharacters(in: trimmed)
        let result = (shortened.isEmpty ? "file" : shortened) + ext
        return reserved.contains(caseKey(result)) ? "_" + result : result
    }

    /// Sanitize and allocate names in the original input order.
    public static func uniqueAll(_ rawNames: [String]) -> [String] {
        var taken = Set<String>()
        return rawNames.map { raw in
            let name = sanitize(raw)
            let (base, ext) = split(name)
            var candidate = name
            var suffix = 2
            while taken.contains(caseKey(candidate)) {
                let suffixText = "-\(suffix)"
                candidate = clamp(base, maxBytes: 255 - ext.utf8.count - suffixText.utf8.count)
                    + suffixText + ext
                suffix += 1
            }
            taken.insert(caseKey(candidate))
            return candidate
        }
    }

    private static func split(_ name: String) -> (String, String) {
        if let dot = name.lastIndex(of: "."), dot != name.startIndex,
           name[dot...].utf8.count <= 10 {
            return (String(name[..<dot]), String(name[dot...]))
        }
        return (name, "")
    }

    private static func clamp(_ value: String, maxBytes: Int) -> String {
        var output = String.UnicodeScalarView()
        var size = 0
        for scalar in value.unicodeScalars {
            let bytes = String(scalar).utf8.count
            if size + bytes > maxBytes { break }
            output.append(scalar)
            size += bytes
        }
        return String(output)
    }
}

/// Prepared attachment metadata; SHA-256 and size describe the exact bytes read.
public struct CaptureAttachment: Encodable {
    public let name: String
    public let mime: String
    public let size: Int64
    public let sha256: String

    public init(name: String, mime: String, size: Int64, sha256: String) throws {
        guard AttachmentNames.isValid(name) else {
            throw CaptureError.invalidAttachmentName(name)
        }
        guard !mime.isEmpty, size >= 0, sha256.utf8.count == 64,
              sha256.utf8.allSatisfy({ (48...57).contains($0) || (97...102).contains($0) }) else {
            throw CaptureError.invalidAttachmentMetadata
        }
        self.name = name
        self.mime = mime
        self.size = size
        self.sha256 = sha256
    }

    /// Read a regular file without following a symlink, hashing in bounded chunks.
    /// The caller must retain the same file bytes until the capture is uploaded.
    public static func prepare(fileURL: URL, name: String, mime: String) throws -> CaptureAttachment {
        guard AttachmentNames.isValid(name) else {
            throw CaptureError.invalidAttachmentName(name)
        }
        guard !mime.isEmpty else { throw CaptureError.invalidAttachmentMetadata }
        guard fileURL.isFileURL else { throw CaptureError.notRegularFile }
        let fd = fileURL.withUnsafeFileSystemRepresentation { path -> Int32 in
            guard let path = path else { return -1 }
            return open(path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK)
        }
        guard fd >= 0 else { throw CaptureError.notRegularFile }
        let handle = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
        defer { try? handle.close() }
        var info = stat()
        guard fstat(fd, &info) == 0, (info.st_mode & mode_t(S_IFMT)) == mode_t(S_IFREG) else {
            throw CaptureError.notRegularFile
        }
        var hash = SHA256()
        var size: Int64 = 0
        while let data = try handle.read(upToCount: 64 * 1024), !data.isEmpty {
            hash.update(data: data)
            size += Int64(data.count)
        }
        let digest = hash.finalize().map { String(format: "%02x", $0) }.joined()
        return try CaptureAttachment(name: name, mime: mime, size: size, sha256: digest)
    }
}
