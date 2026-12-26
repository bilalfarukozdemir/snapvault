# SnapvaultCore

The shared Swift capture protocol library for the future iOS app and share
extension. It uses Foundation and Swift Crypto, and does not require an Apple
developer account or an iOS simulator to test. Use Swift 6.2 or newer with the
checked-in dependency lock.

- Use `CaptureIdentity.generate()` once per capture; verify the generated ID is
  not already in the repository inbox or processed records. Preserve the
  identity and payload in the queue for retries.
- Use `AttachmentNames.uniqueAll` to allocate safe basenames for the capture's
  attachments in their input order. Copy attachments to local stable storage
  before preparing their metadata.
- Use `CaptureAttachment.prepare(fileURL:name:mime:)` to compute the byte count
  and SHA-256 in bounded chunks.
- Create a `CaptureManifest` using the identity, client, URL/text/file content,
  optional note/source app and prepared attachments. Save `jsonData()` as
  `capture.json` under `inbox/<identity.folderName>/`. The uploader is responsible
  for repository collision checks, attachment size/count limits, and publishing
  READY last as described in [SPEC.md](../../SPEC.md).

From the repository root:

```sh
swift test --package-path ios/SnapvaultCore
```

The protocol schema check is also runnable locally:

```sh
pip install -c .github/constraints.txt . jsonschema
export SNAPVAULT_SCHEMA_FIXTURE_DIR="$(mktemp -d)"
swift test --package-path ios/SnapvaultCore
python ios/SnapvaultCore/validate_manifests.py "$SNAPVAULT_SCHEMA_FIXTURE_DIR"
```
