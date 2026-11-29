# 0003. Folder approval and file-skipping rules

Date: 2026-11-29 · Status: accepted

## Context

FileDora must only search folders the user approves, and refuse folders that would give it far
broader access than intended. Some rules needed a precise definition.

## Decision

- **Refused folders:** filesystem and drive roots; the home folder and any folder containing it
  (such as `C:\Users` or `/home`); UNC, device and network-drive paths (mapped drives on Windows;
  NFS, SMB, SSHFS and similar mounts on Linux); system folders and anything inside them; folders
  that are themselves links, junctions or reparse points; Windows device names and alternate
  data streams.
- **Fail closed:** if a rule cannot be checked (for example, Linux mount information is
  unreadable), the folder is refused.
- **Real paths are stored.** A folder reached through a link is stored as its real location.
- **Overlapping folders are allowed.** Approving `Notes` and `Notes/School` is fine; searches
  remove duplicates so no file appears twice.
- **"Hidden" on Windows** means a name starting with a dot *or* the hidden or system file
  attribute. On Linux it means a name starting with a dot.
- **`FILEDORA_CONFIG_DIR`** may override where the config is stored. It changes only where
  settings live, never what can be searched, and it lets tests use a temporary folder.

## Consequences

- Users with data in places like `/srv` or `/opt` can't approve those folders in v1.
- Approving a broad but legitimate folder such as `D:\` is refused; users approve subfolders
  instead.
