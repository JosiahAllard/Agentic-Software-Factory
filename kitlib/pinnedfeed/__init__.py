"""kitlib.pinnedfeed: a sha256-pinned feed folder checked before a reader uses its files.

- verify: the pin is the sha256 of the folder's SHA256SUMS; the files a reader names are checked
  against the lines it lists.
"""
