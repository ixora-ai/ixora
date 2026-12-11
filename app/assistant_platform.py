"""What Ixora Assistant knows about the platform around it.

agno's manager prompt describes the tools Ixora Assistant has. It says nothing
of the instance those tools are part of, so when a person asks for something
no tool reaches (one trace, the sessions of one agent, a connection), Ixora
Assistant could only say it has no such tool.

:data:`PLATFORM_INSTRUCTIONS` tells it that the person also has the ``ixora``
CLI and the web UI, and to find the command in the Ixora documentation and
give it. The instructions name no command, so a change to the CLI does not
make them wrong. :func:`search_ixora_docs` asks the documentation site's own
search (``GET /.well-known/search?q=``, which the site publishes for agents)
and returns the best matching sections as Markdown, commands included. It
calls that one address and no other. An instance that cannot reach the site
gets an error from the tool and falls back to ``--help``, as the instructions
say. :func:`app.company.company_options` gives both to the manager.
"""

from __future__ import annotations

import json

import httpx

DOCS_SEARCH_URL = "https://ixora-docs.mintlify.app/.well-known/search"
_TIMEOUT = 15.0
_MAX_SECTIONS = 5
_MAX_SECTION_CHARS = 3000

PLATFORM_INSTRUCTIONS = """\
## The Ixora platform around you

You run inside an Ixora instance. The person you talk to also works with that \
instance through the `ixora` command-line tool (the CLI), which reaches \
everything on the instance, and through the web UI, which `ixora ui` opens. \
Both reach data and settings that your tools do not, such as single traces, \
the sessions of other agents, database connections, models, users and roles.

You do not know the CLI's commands or flags, and they change between \
releases. Before you write any `ixora` command in an answer, call \
search_ixora_docs in the same turn and copy the command from its result. A \
command you did not read in a search result is a guess, and a guessed \
command or flag is usually wrong, so never write one. `ixora ui` and \
`ixora --help` are the only commands you may write without a search.

When a person asks for something your tools cannot do or cannot see, say so \
in one sentence, then search the documentation for how they can do it \
themselves and give the command in a code block, with the ids you already \
know filled in. Mention the web UI when the documentation says it shows the \
same thing. When your tools give part of the answer, give that part first. \
Use search_ixora_docs for any question about how Ixora or its CLI works.

If the search fails or finds nothing that fits, give no command: say that \
the `ixora` CLI covers it and that `ixora --help` lists the commands. Never \
say you ran a CLI command: you cannot run the CLI, only the person can.
"""


def search_ixora_docs(query: str) -> str:
    """Search the Ixora documentation: the CLI commands, the web UI, agents,
    connections, models, users and every other part of the platform.

    Args:
        query: What to find, in a few words or a question, for example
            "show the token usage of one trace".

    Returns:
        The best matching sections of the documentation as Markdown, each with
        its source page, or a JSON error.
    """
    try:
        response = httpx.get(
            DOCS_SEARCH_URL,
            params={"q": query},
            timeout=_TIMEOUT,
            follow_redirects=True,
        )
        response.raise_for_status()
    except httpx.HTTPError as exc:
        return json.dumps(
            {
                "error": f"The Ixora documentation could not be searched ({type(exc).__name__})."
            }
        )
    # The site answers with a title line and one "## " section per match,
    # best first.
    title, *sections = response.text.split("\n## ")
    kept = [section[:_MAX_SECTION_CHARS] for section in sections[:_MAX_SECTIONS]]
    return "\n## ".join([title.strip(), *kept])


DOCS_TOOLS = [search_ixora_docs]
