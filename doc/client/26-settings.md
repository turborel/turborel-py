# Settings

[Contents](README.md)

## NAME

`turborel.client.Settings`, `Options`: connection settings from outside
the program, and connecting by them.

## SYNOPSIS

```python
Settings.from_uri(uri) -> Settings
Settings.resolve(options=None) -> Settings
Settings.resolve_in(options, variable) -> Settings
settings.connect() -> Connection
settings.password_for(host) -> str | None

Options(values=None)
Options.from_uri(uri) -> Options
options.set(key, value) -> Options | options.get(key) | options.over(lower)
Options.environment(variable) -> Options

role(connection) -> Role
TlsMode, TargetRole, LoadBalance, ChannelBinding, Role, TlsFiles
KEYS, ENVIRONMENT, SCHEME, DEFAULT_HOST, DEFAULT_SERVICE_FILE, DEFAULT_PASSFILE
```

## DESCRIPTION

**Options.** An `Options` is a layer of settings, each by one of the
names of `KEYS`. `set` refuses a name no setting has. `over` lays one
layer over another, each setting taken from the upper where it has it.
`Options.environment` reads each variable of `ENVIRONMENT` through
`variable`, an empty one giving nothing. `from_uri` reads a URI:

```text
turborel://[<user>[:<password>]@][<host>[:<port>][,<host>[:<port>]]...][/[<database>]][?<key>=<value>[&<key>=<value>]...]
```

its user, password, hosts and values percent-encoded, an IPv6 address
in brackets, a host's path a Unix socket, or on Windows a named pipe.
Its path names the database, as the setting `database` does; empty or
`/` alone, none. A URI of another scheme, a path of two segments, a key
no setting has or a pair without `=` is refused.

**Settings.** `resolve_in` lays the program's options over the section
of the service file the setting `service` names, `service_file` or
`~/.turborel_service.conf`, over the environment, over the defaults,
and reads them into a `Settings`: `hosts`, each a `Tcp` or `Local`
target; `user`; `password`; `tls_mode`; `channel_binding`;
`application_name`; `connect_timeout`, in seconds, None for no limit;
`passfile`, `~/.turborel_pass` by default; `target`; `load_balance`;
`database`; `role`; `range`, None or a number from 1; `tls`, a `TlsFiles` of `roots`, `system_roots`,
`certificate`, `key`, `server_name`, `least_version`, `key_exchange`,
and `held_chain` and `held_key`; and `key_cache`. `holding(chain, key)`
gives the settings with a client certificate chain and key held in
memory, PEM, presented in place of the files for the connections made
after, never written to a file: on Linux, by an anonymous file of
memory; elsewhere refused, SQLSTATE 08006. `resolve` reads the process's
environment; `from_uri` resolves a URI. Its `repr` never shows the
password. `password_for` gives the settings' password, else the
password file's for a host, its port, 7422 for a local socket, and the
user, the file read only if it is a regular file, or a link to one.

**The service file.** Sections `[<name>]`, then lines `<key> =
<value>`; `#` comments and blank lines skipped. A section cannot set
`service` or `service_file`. A malformed line is refused, its file and
line named.

**The password file.** Lines `<host>:<port>:<user>:<password>`; a field
`*` matches anything; `\` takes the character after it as it is; `#`
begins a comment; a line of fewer fields is skipped; the first line
that matches is taken.

**Connecting.** `connect` tries each host, in order or, with
`LoadBalance.RANDOM`, in an order drawn for each connection, and each
address a name resolves to, every step within `connect_timeout`. Over
TCP it uses TLS as `tls_mode` says: `DISABLE`; `PREFER`, TLS, else
plain TCP, connecting again after a failed handshake; `REQUIRE`;
`VERIFY_CA`, the server's certificate checked against the authorities
trusted; `VERIFY_FULL`, the default, and its name against `server_name`,
else the host's. Over a local socket, no TLS. A mode that verifies with
no authority trusted is refused before connecting, and a handshake that
fails says what to do: trust the authority by `tls_roots`, or name a
weaker mode knowingly. It proves a password by SCRAM-SHA-256, bound by
the server's certificate as `binding_for` gives: the `channel_binding`
named, else `require` over TLS a verifying mode checks, else `prefer`; with none, the certificate `tls.certificate` names, presented
with `tls.key`; else trust. It sends `application_name` as the
connection attribute `application`, one longer than 1024 bytes refused
with SQLSTATE 08001 before any connection, and asks every capability
but compression, `range` among them whether or not the settings name a
range (Turborel's RULES.md D3619). A `range` setting is sent as Hello's
attribute `range` (D3610); one not a whole number from 1 is refused with
SQLSTATE 08001, and a server that is no node of a cluster refuses it
with 08004. A node that does not write the range refuses with 08T03 and
the host and port of the node that does, in its detail, an IPv6 address
in brackets: that node is connected to at once, with the same settings,
TLS verifying its certificate for the host the address names, as far as
three times in a row, before the next host; an 08T03 naming no address,
or a fourth, is a refusal like any other. On a compute node or a
follower, a connection's database is the node's default range unless it
names another, each range a database named `RANGE_n`, as
`turborel://app@follower1:7422/RANGE_1`. A node of several ranges with
no default range refuses a connection naming no range and no database
with 08T05, its message naming the ranges it serves; it is passed for
the next host, as any refusal. A server unreachable, refusing the user, or not of the
role `target` asks is passed for the next; the first kept is given. A
refusal of SQLSTATE 08T01 is not to be retried: it is given at once,
and no next server is tried. A server answering SQLSTATE TBS01 or
TBR04, which serves nothing until it is stopped, is passed for the next,
as one gone. So is one refusing a login with 53100 as its database waits
for room under STORAGE.MAX_BYTES, which lasts until an operator acts: no
round is made again for it. A round of the hosts that kept none, one
refusing with SQLSTATE 08T02 as its database is opened again in place,
or as a replica's database made anew, or whose log was lost, awaits its
group's state, is made again after a wait, while the wait ends within
`connect_timeout` from the first round. Each wait is twice the one
before, at least as long as the round took and at least a millisecond;
with `connect_timeout=0`, no limit, no round is made again.
The connections one `Settings` makes share its `key_cache`.

**Roles.** `role` gives a connection's server's `Role`, `READ_WRITE`,
`READ_ONLY` or `UNKNOWN`: as SERVER_READ_ONLY last told it, else by a
query of INFORMATION_SCHEMA.REPLICAS, run as its own transaction; a
server alone, which has no REPLICAS, is read-write, and a replica whose
row the session cannot see unknown.

## ERRORS

| Condition | SQLCODE, SQLSTATE |
|---|---|
| A setting or URI that cannot be read, a service file unread or without the section, no user, a server not of the role asked | -919, 08001 |
| No server kept, of several | -919, 08001, naming each address and why; 28000 if the last refused the user |
| Of one server tried, its own failure | as it failed |
| A password over plain TCP; `channel_binding=require` of settings that cannot bind | -919, 28000 |
| A TLS file that cannot be read, a certificate without its key, a verifying mode with no authority trusted | -919, 08006 |

## EXAMPLES

```python
from turborel.client import Options, Settings

options = Options.from_uri("turborel://ann@db1:7000,db2/?target=read-write")
settings = Settings.resolve_in(options, {"TURBOREL_PORT": "7500"}.get)
print(settings.hosts)
print(settings.user, settings.target)
```

```text
(Tcp(host='db1', port=7000), Tcp(host='db2', port=7500))
ann TargetRole.READ_WRITE
```

## SEE ALSO

[Settings](../user/09-settings.md), the chapter;
[Appendix C: Settings](../appendix/c-settings.md);
[Connections](21-connections.md).
