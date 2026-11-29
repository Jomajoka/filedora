# 0004. Fail closed on unsupported operating systems

Date: 2026-11-29 · Status: accepted

## Context

FileDora's file policy relies on operating-system-specific checks: how links and junctions
appear, how network drives are detected, which folders are system folders, how files are marked
hidden, and whether paths are case-sensitive. These checks exist for Windows and Linux only.

A contributor reported that tests fail on macOS. Looking into it showed a wider problem: on
macOS, FileDora would have run with incomplete protection. Drives there are usually
case-insensitive (but paths were compared case-sensitively), network mounts were not detected,
macOS system folders such as `/System` were not refused, and the macOS hidden flag was ignored.

## Decision

On any operating system other than Windows and Linux, FileDora refuses to approve folders and
refuses to search. This follows the project's rule that a check which cannot be made counts as
a failure.

## Consequences

- FileDora cannot be used on macOS until macOS-specific checks and tests are written.
- Contributors on macOS rely on CI, or use a Linux virtual machine or container, to run tests.
- Adding a platform later means implementing and testing each of the checks above for it.
