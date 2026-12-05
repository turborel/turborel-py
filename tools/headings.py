"""The headings a test may cite, as turborel's documents give them.

Taken from turborel's doc/client/05-protocol.md (`PROTOCOL`), and from
03-library.md and 04-library-connections.md (`CLIENT`), at main's commit
6ed0dbdf. A heading the documents rename or add is changed here in the
same commit as the code that follows it (RULES.md D6, R-TRACE-2). Each
document's title, its first heading, is one of its headings too.
"""

from __future__ import annotations

from typing import Final

PROTOCOL: Final = frozenset(
    {
        "The Native Protocol",
        "Frames",
        "Compressed frames",
        "Values and fields",
        "Data types",
        "Values",
        "JSON values",
        "Composite fields",
        "Declared types",
        "The tail",
        "Opening a connection",
        "Mechanisms",
        "Capabilities",
        "Requests",
        "Hello 'H'",
        "Answer 'A'",
        "Query 'Q'",
        "Prepare 'P'",
        "Execute 'E'",
        "Fetch 'F'",
        "Close 'C'",
        "Deallocate 'D'",
        "Lob 'L'",
        "Cancel 'Z'",
        "Terminate 'X'",
        "Describe 'Y'",
        "Ping 'G'",
        "Reset 'W'",
        "ChangeUser 'U'",
        "CopyIn 'I'",
        "CopyData 'J'",
        "CopyColumns 'O'",
        "CopyEnd 'N'",
        "Replies",
        "Challenge 'C'",
        "Ready 'R'",
        "Prepared 'P'",
        "Parameter modes",
        "Debug 'V'",
        "Debugged 'V'",
        "Event 'W'",
        "A refusal before Hello",
        "A refusal not to be retried",
        "The end of a connection",
        "See also",
        "Description 'D'",
        "Rows 'B'",
        "Suspended 'S'",
        "Complete 'K'",
        "Error 'E'",
        "Notice 'N'",
        "Status 'T'",
        "Pong 'G'",
        "Conversations",
        "Errors and notices",
        "Sample frames",
        "A worked example",
    }
)
"""The headings of doc/client/05-protocol.md."""

CLIENT: Final = frozenset(
    {
        # 03-library.md
        "The Client Library",
        "Connecting",
        "Timeouts",
        "Running statements",
        "Prepared statements",
        "Debugging routines",
        "Large objects",
        "XML values",
        "UUIDs",
        "Importing",
        "What a connection asks for",
        "What the server tells",
        "Controlling the session",
        "Copying and exporting",
        "The SQL-agent",
        # 04-library-connections.md
        "Connection Settings, Pipelines and Pools",
        "Connecting by settings",
        "Where settings come from",
        "The connection URI",
        "The service file",
        "The password file",
        "Several servers",
        "TLS by mode",
        "Pipelines",
        "Pools",
        "The SCRAM key cache",
        "Versions and key exchange",
        "A certificate held in memory",
        "What the certificate says",
        "Replacing credentials",
        "Transactions over ranges",
        "See also",
    }
)
"""The headings of doc/client/03-library.md and 04-library-connections.md."""

DOCUMENTS: Final = {"PROTOCOL": PROTOCOL, "CLIENT": CLIENT}
"""Each document's tag in a citation, and its headings."""
