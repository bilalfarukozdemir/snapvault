import Foundation
import XCTest
@testable import SnapvaultCore

final class CaptureTests: XCTestCase {
    private func identity(_ id: String = "a1b2c3d4") throws -> CaptureIdentity {
        let date = try XCTUnwrap(ISO8601DateFormatter().date(from: "2026-01-01T12:30:00Z"))
        return try CaptureIdentity(id: id, createdAt: date.addingTimeInterval(0.9))
    }

    private func client() throws -> ClientInfo {
        try ClientInfo(name: "Snapvault test", version: "1.0")
    }

    private func file(_ name: String = "file.txt") throws -> CaptureAttachment {
        try CaptureAttachment(name: name, mime: "text/plain", size: 3,
            sha256: "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")
    }

    private func temporaryDirectory() throws -> URL {
        let directory = FileManager.default.temporaryDirectory
            .appendingPathComponent(UUID().uuidString, isDirectory: true)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: false)
        addTeardownBlock { try FileManager.default.removeItem(at: directory) }
        return directory
    }

    func testIdentityUsesSameUTCSecondForFolderAndManifest() throws {
        let capture = try identity()
        XCTAssertEqual(capture.createdAt, "2026-01-01T12:30:00Z")
        XCTAssertEqual(capture.folderName, "20260101T123000Z-a1b2c3d4")
        XCTAssertThrowsError(try identity("A1b2c3d4"))
        XCTAssertThrowsError(try identity("1234567"))
        XCTAssertThrowsError(try identity("12345678\n"))
        let random = try CaptureIdentity.generate()
        XCTAssertNotNil(random.id.range(of: #"^[0-9a-f]{8}$"#, options: .regularExpression))
    }

    func testManifestKindsAndDeterminism() throws {
        let captures = [
            try CaptureManifest(identity: identity("a1b2c3d4"), client: client(),
                content: .url("https://example.com/article?x=1"), files: [file()], note: "Read later"),
            try CaptureManifest(identity: identity("a1b2c3d5"), client: client(),
                content: .text("Merhaba 🌍\nSecond line"), sourceApp: "Notes"),
            try CaptureManifest(identity: identity("a1b2c3d6"), client: client(),
                content: .file, files: [file()])
        ]
        for (capture, kind) in zip(captures, ["url", "text", "file"]) {
            let bytes = try capture.jsonData()
            XCTAssertEqual(bytes, try capture.jsonData())
            let rebuilt = try CaptureManifest(
                identity: CaptureIdentity(id: capture.identity.id,
                    createdAt: XCTUnwrap(ISO8601DateFormatter().date(from: capture.identity.createdAt))),
                client: ClientInfo(name: capture.client.name, version: capture.client.version,
                                   platform: capture.client.platform),
                content: capture.content, files: capture.files,
                note: capture.note, sourceApp: capture.sourceApp)
            XCTAssertEqual(bytes, try rebuilt.jsonData())
            let object = try XCTUnwrap(JSONSerialization.jsonObject(with: bytes) as? [String: Any])
            XCTAssertEqual(object["schema_version"] as? Int, 1)
            XCTAssertEqual(object["id"] as? String, capture.identity.id)
            XCTAssertEqual(object["created_at"] as? String, capture.identity.createdAt)
            XCTAssertEqual(object["kind"] as? String, kind)
            XCTAssertEqual((object["client"] as? [String: Any])?["platform"] as? String, "ios")
            XCTAssertEqual((object["files"] as? [Any])?.count, capture.files.count)
            switch kind {
            case "url":
                XCTAssertEqual(object["url"] as? String, "https://example.com/article?x=1")
                XCTAssertEqual(object["note"] as? String, "Read later")
                XCTAssertNil(object["text"])
            case "text":
                XCTAssertEqual(object["text"] as? String, "Merhaba 🌍\nSecond line")
                XCTAssertEqual(object["source_app"] as? String, "Notes")
                XCTAssertNil(object["url"])
            default:
                XCTAssertNil(object["url"])
                XCTAssertNil(object["text"])
                let attachment = try XCTUnwrap((object["files"] as? [[String: Any]])?.first)
                XCTAssertEqual(attachment["sha256"] as? String, capture.files.first?.sha256)
                XCTAssertEqual(attachment["size"] as? Int, 3)
            }
            // CI provides a scratch directory; the Python check reads these exact bytes.
            if let output = ProcessInfo.processInfo.environment["SNAPVAULT_SCHEMA_FIXTURE_DIR"] {
                let folder = URL(fileURLWithPath: output, isDirectory: true)
                    .appendingPathComponent(capture.identity.folderName, isDirectory: true)
                try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
                try bytes.write(to: folder.appendingPathComponent("capture.json"))
                for attachment in capture.files {
                    try Data("abc".utf8).write(to: folder.appendingPathComponent(attachment.name))
                }
                try Data().write(to: folder.appendingPathComponent("READY"))
            }
        }
    }

    func testRejectsInvalidManifestInputs() throws {
        let id = try identity(), client = try client()
        XCTAssertThrowsError(try ClientInfo(name: "", version: "1.0"))
        XCTAssertThrowsError(try ClientInfo(name: "App", version: "", platform: "ios"))
        XCTAssertThrowsError(try ClientInfo(name: "App", version: "1.0", platform: ""))
        for url in ["", "ftp://example.com", "https://", "https:///path",
                    "https://example.com/a b", "https://example.com\n"] {
            XCTAssertThrowsError(try CaptureManifest(identity: id, client: client, content: .url(url)))
        }
        XCTAssertNoThrow(try CaptureManifest(identity: id, client: client,
                                            content: .url("https://[::1]:8080/a")))
        XCTAssertThrowsError(try CaptureManifest(identity: id, client: client, content: .file))
        XCTAssertThrowsError(try CaptureManifest(identity: id, client: client, content: .file,
            files: [file("Readme.txt"), file("README.TXT")]))
        // Python's casefold also catches multi-scalar expansions.
        XCTAssertThrowsError(try CaptureManifest(identity: id, client: client, content: .file,
            files: [file("Straße.txt"), file("STRASSE.txt")]))
        let tooBig = try CaptureManifest(identity: id, client: client,
            content: .text(String(repeating: "x", count: 1_000_000)))
        XCTAssertThrowsError(try tooBig.jsonData())
    }

    func testBracketedHostsAndPythonWhitespace() throws {
        let id = try identity("a1b2c3d8"), client = try client()
        for invalid in ["https://[face]/", "https://[:::]/", "https://[1.2.3.4]/",
                        "https://[face]/\u{0301}@x",
                        "https://[face]@x/", "https://foo[bar@x/", "https://face]@x/",
                        "https://foo[bar@[::1]/", "https://example.org/a\u{001c}b", "https://example.org/a\u{001d}b",
                        "https://example.org/a\u{001e}b", "https://example.org/a\u{001f}b"] {
            XCTAssertThrowsError(try CaptureManifest(identity: id, client: client, content: .url(invalid)),
                                 invalid.debugDescription)
        }
        for valid in ["https://[::1]:8080/a", "http://[::ffff:192.0.2.1]/",
                      "https://user@[2001:db8::1]:443/path", "https://example.org/a?b=c",
                      "https://%5Bface%5D@x/", "https://%5Bface%5D@[::ffff:192.0.2.1]:443/path"] {
            XCTAssertNoThrow(try CaptureManifest(identity: id, client: client, content: .url(valid)))
        }
        if let output = ProcessInfo.processInfo.environment["SNAPVAULT_SCHEMA_FIXTURE_DIR"] {
            let capture = try CaptureManifest(identity: id, client: client,
                content: .url("https://%5Bface%5D@[::ffff:192.0.2.1]:443/path"))
            let folder = URL(fileURLWithPath: output, isDirectory: true)
                .appendingPathComponent(id.folderName, isDirectory: true)
            try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
            try capture.jsonData().write(to: folder.appendingPathComponent("capture.json"))
            try Data().write(to: folder.appendingPathComponent("READY"))
        }
    }

    func testSanitizesAndUniquifiesAttachmentNames() {
        for invalid in ["", ".", "..", "foo/bar", "foo\\bar", "a\u{0}b", "a\n", "x\u{7f}",
                        "CAPTURE.JSON", "Ready", "error.MD", String(repeating: "é", count: 128)] {
            XCTAssertFalse(AttachmentNames.isValid(invalid), invalid)
            XCTAssertTrue(AttachmentNames.isValid(AttachmentNames.sanitize(invalid)), invalid)
        }
        XCTAssertEqual(AttachmentNames.sanitize("a/b?.txt"), "a_b_.txt")
        XCTAssertEqual(AttachmentNames.sanitize("READY"), "_READY")
        XCTAssertEqual(AttachmentNames.uniqueAll(["A.txt", "a.txt", "a-2.txt", "a.txt"]),
                       ["A.txt", "a-2.txt", "a-2-2.txt", "a-3.txt"])
        let long = String(repeating: "ş", count: 150) + ".jpg"
        let names = AttachmentNames.uniqueAll([long, long])
        XCTAssertTrue(names.allSatisfy { AttachmentNames.isValid($0) && $0.hasSuffix(".jpg") })
        XCTAssertNotEqual(names[0], names[1])
        let tricky = "ready" + String(repeating: ".", count: 220) + "suffix"
        XCTAssertTrue(AttachmentNames.isValid(AttachmentNames.sanitize(tricky)))
    }

    func testCyrillicCaseFoldCollisionsAndProcessorCompatibility() throws {
        // Python casefold maps these historic Cyrillic small letters to the
        // corresponding ordinary Cyrillic letters, including two forms of te.
        let pairs = [
            ("\u{1c80}", "\u{0432}"), ("\u{1c81}", "\u{0434}"),
            ("\u{1c82}", "\u{043e}"), ("\u{1c83}", "\u{0441}"),
            ("\u{1c84}", "\u{0442}"), ("\u{1c85}", "\u{0442}"),
            ("\u{1c86}", "\u{044a}"), ("\u{1c87}", "\u{0463}"),
            ("\u{1c88}", "\u{a64b}")
        ]
        var rawNames: [String] = []
        let id = try identity("a1b2c3d7"), client = try client()
        for (historic, ordinary) in pairs {
            let variant = historic + "ß.txt", equivalent = ordinary.uppercased() + "SS.TXT"
            XCTAssertEqual(AttachmentNames.caseKey(historic + ".txt"),
                           AttachmentNames.caseKey(ordinary + ".txt"))
            XCTAssertEqual(AttachmentNames.caseKey(variant), AttachmentNames.caseKey(equivalent))
            XCTAssertThrowsError(try CaptureManifest(identity: id, client: client, content: .file,
                files: [file(variant), file(equivalent)]))
            rawNames.append(contentsOf: [variant, equivalent])
        }
        XCTAssertEqual(AttachmentNames.caseKey("\u{1c84}.txt"), AttachmentNames.caseKey("\u{1c85}.txt"))
        // Do not accidentally introduce a dotless-i collision via uppercasing.
        XCTAssertNotEqual(AttachmentNames.caseKey("ı.txt"), AttachmentNames.caseKey("i.txt"))
        rawNames.append(contentsOf: ["ı.txt", "i.txt"])

        let names = AttachmentNames.uniqueAll(rawNames)
        XCTAssertEqual(names.count, rawNames.count)
        XCTAssertEqual(names.first, rawNames.first) // Preserve the original historic letter.
        XCTAssertEqual(Set(names.map(AttachmentNames.caseKey)).count, names.count)
        XCTAssertTrue(names.allSatisfy(AttachmentNames.isValid))
        let capture = try CaptureManifest(identity: id, client: client, content: .file,
            files: names.map { try file($0) })

        // The integration check validates the real fixture with Python's casefold.
        if let output = ProcessInfo.processInfo.environment["SNAPVAULT_SCHEMA_FIXTURE_DIR"] {
            let folder = URL(fileURLWithPath: output, isDirectory: true)
                .appendingPathComponent(id.folderName, isDirectory: true)
            try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
            try capture.jsonData().write(to: folder.appendingPathComponent("capture.json"))
            for name in names {
                try Data("abc".utf8).write(to: folder.appendingPathComponent(name))
            }
            try Data().write(to: folder.appendingPathComponent("READY"))
        }
    }

    func testStreamingHashAndSize() throws {
        let folder = try temporaryDirectory()
        let url = folder.appendingPathComponent("attachment.bin")
        // Several chunks; hash is independently precomputed using Python hashlib.
        let bytes = Data(repeating: 0x61, count: 1_000_000)
        try bytes.write(to: url)
        let metadata = try CaptureAttachment.prepare(fileURL: url, name: "attachment.bin",
                                                     mime: "application/octet-stream")
        XCTAssertEqual(metadata.size, 1_000_000)
        XCTAssertEqual(metadata.sha256, "cdc76e5c9914fb9281a1c7e284d73e67f1809a48a497200e046d39ccc7112cd0")

        let empty = folder.appendingPathComponent("empty")
        try Data().write(to: empty)
        let emptyAttachment = try CaptureAttachment.prepare(fileURL: empty, name: "empty",
                                                            mime: "application/octet-stream")
        XCTAssertEqual(emptyAttachment.size, 0)
        XCTAssertEqual(emptyAttachment.sha256,
                       "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855")
        let symlink = folder.appendingPathComponent("link")
        try FileManager.default.createSymbolicLink(at: symlink, withDestinationURL: url)
        XCTAssertThrowsError(try CaptureAttachment.prepare(fileURL: symlink, name: "link", mime: "x"))
        XCTAssertThrowsError(try CaptureAttachment.prepare(fileURL: folder, name: "dir", mime: "x"))
        XCTAssertThrowsError(try CaptureAttachment(name: "valid", mime: "", size: 0, sha256: metadata.sha256))
        XCTAssertThrowsError(try CaptureAttachment(name: "valid", mime: "text/plain", size: -1,
                                                   sha256: metadata.sha256))
        XCTAssertThrowsError(try CaptureAttachment(name: "valid", mime: "text/plain", size: 0, sha256: "bad"))
    }
}
