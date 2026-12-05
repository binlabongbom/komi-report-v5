# Read-only Windows package-handle lab boundary

Base: `e69fdf426f35a176e92dcddea1ecb28a12ef5947`. Production app source,
schema 35, approval/signature rules, default policy and native apply are unchanged.
No real package, installer, signing, process/service launch, endpoint, deployment,
VM/printer/customer operation or network beyond validation CI is involved.

## Existing abstraction and chosen scope

`ApplyCoordinator` requires a trusted in-process broker capability, but no native
broker or protected-cache provider is supplied. Its documentation already requires
the future broker to resolve its own authenticated immutable payload. The normal
manager still hands a path to an adapter; the last-backup recheck does not make
that a handle-pinned privileged handoff. There is no native launch implementation
that can safely be connected in this task.

`tools/lab/update_file_pin.py` therefore implements only a Windows read witness,
outside app runtime/package staging. No CLI, policy loader or activation path is
added. It reuses `ApplyReview` as the exact review label, not as proof of approval.
Every returned `PinEvidence.production_authorized` is **False**; it cannot certify
ownership/ACL, policy, registration or a native installer operation.

## Primitive and disposal contract

- The leaf is always the expected lowercase SHA-256 plus `.artifact`, never a
  filename/command from a package. Review hash formats and exact integer size are
  checked before native/file access; relative, UNC/device and parent-traversal
  cache syntax is refused. The drive must be fixed/local. No remote fallback.
- Explicit `CreateFileW` opens the ordinary local cache directory and file with
  READ access and **FILE_SHARE_READ only**, non-inheritable handles and
  OPEN_REPARSE_POINT. The file must be a disk regular file, not a directory or
  reparse point, with one hard link. Handle-derived final paths, volume/file IDs
  and size bind the ordinary file structurally to the held lab directory.
- Size/SHA-256 are read using `ReadFile` on that exact open handle. A scoped
  `BorrowedPackage` exposes immutable evidence and `verify_same_bytes()`, which
  rereads the same handle. It exposes no path, raw handle, fileno, install or
  launch operation. A synchronous fake-broker claim can borrow this witness
  without stopping services, changing its reserved phase or entering an installer.
- Both handles remain held through the callback/context. Exit invalidates all
  borrowed readers before handle disposal. `ExitStack` attempts both closes even
  when a consumer or close callback raises. A disposed reader fails closed.

These are read-only/local operations over inert fixture bytes, not an exploit or
an attempt to bypass a production privilege boundary.

## What actual Windows tests must establish

The new 27-case file includes 13 portable input/default refusals and 14 cases
that require real Windows handle semantics. The Windows workflow requires all
27 to pass with no skips. Cloud Linux can run the 13 portable cases; it must skip
the 14 native cases and cannot claim that ordinary writes/replacement are denied.

Native cases use fresh inert regular files to verify:

- exact independent hash/size/review and handle-derived identity; repeat read
  through one borrowed object; ordinary write opens, replacement and deletion
  refused while pinned, then writes and cache rename allowed after disposal;
- existing writable opens cause refusal rather than an immutability claim;
- changed digest/size, absent in-cache file and nonlocal syntax refuse before
  handoff; a matching outside-cache file is never adopted;
- consumer exception, cancellation and interruption invalidate the reader and
  release both handles; identity/read failures release handles before handoff;
- a simulated error **after** the first successful close still attempts the
  second close. This does not prove recovery from an actual kernel close failure;
- the existing synthetic broker claim can compare the same `ApplyReview` and
  inert prepared bytes without native apply, DB changes or fake service stops.

No executable payload is used. The existing update/backup/closed-profile suites
remain validation-only and select no native OS-signer or installer execution.

```sh
TMPDIR=/workspace/scratch source/.venv/bin/python tools/ci/run_desktop_tests.py --batch-size 1 --output-dir /workspace/scratch/update-handle-validation --files test_update_file_pin.py
```

Consult the exact commit/Windows run for actual outcomes, not this expected matrix.
The future full-suite inventory includes these cases; a full rerun is not claimed.

## Exact gates still absent (do not enable native apply)

1. **Protected cache authority.** The primitive does not establish owner/SID/ACL
   provenance or exclusive producer ownership. Parent path checks and matching
   final path strings are not an atomic handle-root-relative open under hostile
   ancestor replacement. A trusted installed provider must own the cache and its
   path/volume ancestry before ingest, reject untrusted reparse/alias paths and
   supply independently verified cache identity and access control. A user-chosen
   path or a local JSON boolean cannot certify this. No such provider is enrolled.
2. **All writable aliases.** Ordinary sharing refusals are not proof against every
   preexisting writable mapping/section or other storage mutation mechanism. A
   protected producer/cache lifecycle must rule those out before acceptance.
   The test intentionally does not create mappings, links or malicious payloads.
3. **Trust and current admission.** Real approved policy, issuer/publisher pins,
   receipt challenge/scope/expiry and durable transaction/writer exclusion must
   independently authorize the exact registered review. This file reader does
   not verify signatures or replace any existing verification. Test keys/journals
   and `PinEvidence` must never be enrolled as production authority.
4. **Native consumption.** The repo has no reviewed adapter proving that Windows
   signature verification and the actual approved installer consume these same
   bytes while required handles, ACL protections and admission remain held.
   A path reopen, asynchronous callback after disposal, unreviewed launcher or
   privilege/UAC bypass is not a solution. The lab reader cannot launch anything.
5. **Installed/native acceptance.** Real broker identity, installer engine's file
   sharing/reopen behavior, cleanup/cancellation/crash and rollback continuity
   require an authorized installed lab and approved artifact. An offline installer
   is not automatically trusted or compatible with this handle contract. No
   installer is built, opened or run here, and no deployment readiness is claimed.
