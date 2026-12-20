# hatchway.tree

Read-only access to allowlisted folder trees: the `tree` rule kind.

A `tree` rule lets an agent list a folder or read a text file anywhere under the folders a
machine’s `config.toml` names, and nowhere else:

```default
[trees.files]
roots = { PP = "~/projects" }          # name -> folder; nothing is served without one
deny = ["~/projects/clients", "*recordings*"]   # required: [] is a decision too
max_bytes = 524288                     # a read is cut there, and says so
max_entries = 500                      # a listing is cut there, and says so
```

The rule names the tree and the action (`list` or `read`); the folders, the deny list and
the caps are the machine’s, in one place (its config), never the profile’s.

What keeps a request inside, in order:

1. **The words.** A path is absolute, `~/...`, or starts with a root’s name (`PP/...`,
   also `$PP/...`); a `..` part or an empty part (`a//b`) is refused outright.
2. **The canonical path.** The path is resolved (every symlink followed) and both the path as
   asked and the path it resolves to must lie under a root. A symlink inside a root that leads
   out of every root is refused, whatever it is called.
3. **The deny list**, checked on the path as asked and on the path it resolves to: a built-in
   floor that a config cannot remove (any hidden part such as `.env`, `.git`, `.ssh`; key,
   certificate, credential, token, cookie and secret files), plus the config’s own entries.
   Names are compared by a caseless key (Unicode case folding and normalisation), the way a
   case-insensitive file system (APFS, NTFS) compares them, so `Clients` or `ſecret` (long
   s) cannot slip past `clients` or `*secret*`.
4. **The open.** The resolved path is opened one part at a time from `/` with
   `O_NOFOLLOW`, so a part swapped for a symlink after the check is refused rather than
   followed. Where the system says which path an open file has (`F_GETPATH` on macOS,
   `/proc/self/fd` on Linux), that on-disk spelling is checked again. Only a regular file on
   the root’s own device is read: never a FIFO, a device, a mount, a file with other names (a
   hard link, which could be a secret under an innocent name), a binary, or a text holding a
   private key or a token.

Nothing here writes, runs or creates anything. The gate logs every request, as for any rule.

```pycon
>>> import tempfile, os
>>> d = Path(tempfile.mkdtemp()).resolve()
>>> _ = (d / "notes.md").write_text("hello")
>>> _ = (d / ".env").write_text("SECRET=1")
>>> t = Tree.from_mapping({"roots": {"PP": str(d)}, "deny": []})
>>> read_text(locate("PP/notes.md", t), t)
'hello'
>>> locate("PP/.env", t)
'hidden files and folders are never served'
>>> locate("/etc/passwd", t)
'outside the allowed folders (a listing with no path names them)'
```

### Module Attributes

| [`BINARY_PROBE`](#hatchway.tree.BINARY_PROBE)      | Bytes looked at for a NUL byte, the sign of a binary file.                                                        |
|--------------------------------------------------------------------|-------------------------------------------------------------------------------------------------------------------|
| [`DFLT_TREE_PATTERN`](#hatchway.tree.DFLT_TREE_PATTERN) | printable, no control characters, bounded.                                                                        |
| [`DENY_FLOOR`](#hatchway.tree.DENY_FLOOR)        | names (matched by caseless key, on every part of a path) that are never served, whatever the config says.         |
| [`SECRET_MARKERS`](#hatchway.tree.SECRET_MARKERS)    | a file holding one is never served, whatever its name (a copy, a rename, a hard link the name checks cannot see). |

### Functions

| [`denial`](#hatchway.tree.denial)(path, root, \*[, deny])   | Why `path` (under `root`) is never served, or `""`.                                                                                                                          |
|-----------------------------------------------------------------------------------|------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`key`](#hatchway.tree.key)(name)                        | A name as a case-insensitive file system compares it: folded and normalised.                                                                                                 |
| [`list_dir`](#hatchway.tree.list_dir)(located, tree)          | One line per entry of a folder (`d`/`f`/`l`, time, size, name), cut at `tree.max_entries`; never follows a link, and leaves out hidden and refused entries, saying how many. |
| [`list_roots`](#hatchway.tree.list_roots)(tree)                 | The folders this tree serves, by name: what a path may start with.                                                                                                           |
| [`locate`](#hatchway.tree.locate)(arg, tree)                | Check the path `arg` names against `tree`: a [`Located`](#hatchway.tree.Located), or why not.                                                           |
| [`read_text`](#hatchway.tree.read_text)(located, tree)         | The text of one regular file, cut at `tree.max_bytes` with a line saying so.                                                                                                 |
| [`trees_from_config`](#hatchway.tree.trees_from_config)(d)             | Every `[trees.NAME]` table of a config, parsed.                                                                                                                              |

### Classes

| [`Located`](#hatchway.tree.Located)(root, real)                         | A path the checks let through: its root, and its resolved path (no symlink in it).   |
|----------------------------------------------------------------------------------------------|--------------------------------------------------------------------------------------|
| [`Root`](#hatchway.tree.Root)(name, given, real)                     | One allowed folder: its name, the folder as configured and where it resolves.        |
| [`Tree`](#hatchway.tree.Tree)(roots[, deny, max_bytes, max_entries]) | One configured tree: its roots, the deny entries added to the floor, and the caps.   |

### Exceptions

| [`TreeRefusal`](#hatchway.tree.TreeRefusal)   | A located path that still cannot be served (it changed, or it is not text).   |
|----------------------------------------------------------------|-------------------------------------------------------------------------------|

### hatchway.tree.BINARY_PROBE *= 8192*

Bytes looked at for a NUL byte, the sign of a binary file.

### hatchway.tree.DENY_FLOOR *= ('\*.pem', '\*.key', '\*.p12', '\*.pfx', '\*.p8', '\*.der', '\*.asc', '\*.jks', '\*.keystore', '\*.kdbx', '\*.gpg', '\*.ppk', '\*.ovpn', '\*.agekey', 'key.txt', 'keys.txt', '\*.keychain\*', '\*.mobileprovision', 'authkey_\*', 'wallet.dat', 'id_rsa\*', 'id_dsa\*', 'id_ecdsa\*', 'id_ed25519\*', 'authorized_keys', 'known_hosts', '\*secret\*', '\*credential\*', '\*password\*', '\*passwd\*', '\*apikey\*', '\*api_key\*', '\*api-key\*', '\*token\*.json', '\*tokens\*', '\*.token', 'token', 'token.txt', '\*_token', '\*-token', '\*.env', 'env.local', '\*.netrc', '\*.pypirc', '\*.npmrc', '\*htpasswd\*', 'rclone.conf', 'service-account\*.json', 'firebase-adminsdk\*', 'kubeconfig\*', '\*.kubeconfig', '\*.tfstate\*', '\*.tfvars', '\*cookie\*', '\*.har', 'auth.json', '\*storage\*state\*')*

names (matched by caseless key, on every part of a path) that are never served,
whatever the config says. Hidden parts (`.env`, `.git`, `.ssh`) are refused separately.

* **Type:**
  The floor

### hatchway.tree.DFLT_TREE_PATTERN *= '[^\\\\x00-\\\\x1f\\\\x7f]{1,1024}'*

printable, no control characters, bounded.

* **Type:**
  What a tree path may look like as a word

### *class* hatchway.tree.Located(root, real)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

A path the checks let through: its root, and its resolved path (no symlink in it).

#### *property* shown *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)*

how the path is named back to the agent (never the absolute path).

* **Type:**
  `ROOT/rel`

### *class* hatchway.tree.Root(name, given, real)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

One allowed folder: its name, the folder as configured and where it resolves.

### hatchway.tree.SECRET_MARKERS *= re.compile(b'-{5}BEGIN [A-Z0-9 ]\*PRIVATE KEY-{5}|BEGIN PGP PRIVATE KEY|AGE-SECRET-KEY-1|"private_key"\\\\s\*:|aws_secret_access_key\\\\s\*=|"refresh_token"\\\\s\*:|client-key-data:|\\\\bghp_[A-Za-z0-9]{30,}|\\\\bgithub_pat_[)*

a file holding one is never served, whatever
its name (a copy, a rename, a hard link the name checks cannot see).

* **Type:**
  Text that marks a private key or a live token

### *class* hatchway.tree.Tree(roots, deny=(), max_bytes=524288, max_entries=500)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

One configured tree: its roots, the deny entries added to the floor, and the caps.

#### *classmethod* from_mapping(d, `*`, name='files')

Read `[trees.NAME]`; anything malformed raises, so the gate fails closed.

`deny` must be stated, even as `[]`: private folders are left out by a decision,
never served by an omission.

```pycon
>>> Tree.from_mapping({"roots": {}})
Traceback (most recent call last):
...
ValueError: [trees.files] roots must name at least one folder: {NAME = "path"}
```

* **Return type:**
  [`Tree`](#hatchway.tree.Tree)

#### guarding(\*paths)

This tree with `paths` (the gate’s own config and records) denied as well.

* **Return type:**
  [`Tree`](#hatchway.tree.Tree)

### *exception* hatchway.tree.TreeRefusal

Bases: [`Exception`](https://docs.python.org/3/builtins/exceptions.html#Exception)

A located path that still cannot be served (it changed, or it is not text).

### hatchway.tree.denial(path, root, `*`, deny=())

Why `path` (under `root`) is never served, or `""`.

The floor is checked on every part below the root; a config entry is a name glob (no
`/`: any part), a path glob relative to every root (`clients/*`), or an absolute
folder (`~/projects/clients`) that the path must not be in. Every comparison is by
caseless key.

```pycon
>>> r = Root("PP", Path("/p"), Path("/p"))
>>> denial(Path("/p/a/.git/config"), r)
'hidden files and folders are never served'
>>> denial(Path("/p/a/server.KEY"), r)
'this file or folder is never served (secrets, keys and private folders)'
>>> denial(Path("/p/Clients/x/notes.md"), r, deny=["/p/clients"])
'this file or folder is never served (secrets, keys and private folders)'
>>> denial(Path("/p/a/notes.md"), r, deny=["/p/clients", "*recordings*"])
''
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### hatchway.tree.key(name)

A name as a case-insensitive file system compares it: folded and normalised.

```pycon
>>> key("Client_ſecret.JSON") == key("client_secret.json")
True
>>> key("STRASSE") == key("straße")
True
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### hatchway.tree.list_dir(located, tree)

One line per entry of a folder (`d`/`f`/`l`, time, size, name), cut at
`tree.max_entries`; never follows a link, and leaves out hidden and refused entries,
saying how many.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### hatchway.tree.list_roots(tree)

The folders this tree serves, by name: what a path may start with.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### hatchway.tree.locate(arg, tree)

Check the path `arg` names against `tree`: a [`Located`](#hatchway.tree.Located), or why not.

Both the path as asked and the path it resolves to must lie under a root and pass the
deny list; a path that does not exist is refused like one outside (nothing about the
machine’s files outside the roots is said). Never raises for anything the path holds.

* **Return type:**
  [`Located`](#hatchway.tree.Located) | [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### hatchway.tree.read_text(located, tree)

The text of one regular file, cut at `tree.max_bytes` with a line saying so.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### hatchway.tree.trees_from_config(d)

Every `[trees.NAME]` table of a config, parsed.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Tree`](#hatchway.tree.Tree)]
