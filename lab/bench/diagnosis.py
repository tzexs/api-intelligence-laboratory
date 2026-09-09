"""What a block reason means in words, and who can lift it.

A :class:`~lab.bench.plan.BlockReason` is a slug: a fact the machine can act on
and a person cannot. ``missing_required_parameter`` tells a reader that
something is wrong and nothing about what to do next -- and the reader of these
screens is frequently *not the person who can fix it*. What they need to leave
with is an errand: what is missing, and whom to ask.

So each reason gets three things, here and nowhere else:

    sentence   what is wrong, naming the thing rather than its class
    fix        what the next action is
    audience   who can take it

``audience`` is the load-bearing column. It is what turns a refusal into
something a person can forward to the team that publishes the API.

Two rules govern the wording, and both are older than this module.

*Name the thing, never only its class.* "needs settlementDate" and not "missing
required parameter". The planner already knows the name; what was missing was a
route for it to travel, not the knowledge -- see :attr:`RequestPlan.subjects`.

*Say what is not known separately from what is known to be wrong.* This is the
``unknown`` != ``no`` rule of Findings 0007 carried up into English.
``credential_unresolved`` is never phrased as an absence, because "there is no
key in the vault" and "we could not reach the vault" send a reader to two
different people.

One table, in one module, because the API screen, the endpoint screen and the
run report all say these sentences, and a reader who meets three wordings for
one state learns only that the instrument is guessing.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any

#: How many subjects a sentence names before it stops listing and counts. Four
#: names is a sentence; fifty is a wall, and the aggregate that produced them
#: keeps the full list beside it for anyone who wants it.
NAMED_LIMIT = 4


class Audience(StrEnum):
    """Who can lift a block.

    Four, because four different people are on the other end of these sentences
    and the whole point of the module is telling them apart. ``OPERATOR`` is the
    person reading the screen; the rest are somebody they have to go and ask.
    """

    OPERATOR = "operator"
    PROVIDER = "provider"
    PLATFORM = "platform"
    ACCOUNT = "account"


AUDIENCE_LABEL: dict[Audience, str] = {
    Audience.OPERATOR: "you",
    Audience.PROVIDER: "whoever publishes this API",
    Audience.PLATFORM: "whoever runs this workspace's infrastructure",
    Audience.ACCOUNT: "whoever holds the account with this provider",
}


@dataclass(frozen=True)
class _Wording:
    """One row of the table. ``named`` is empty when naming adds nothing."""

    bare: str
    named: str
    fix: str
    audience: Audience
    #: What the subjects *are*, plural, for a screen that has to summarise a list
    #: too long to print. "3 parameters" is wrong about three HTTP verbs, and a
    #: reader who notices that stops trusting the rest of the sentence.
    subject_noun: str = "subjects"


#: The table. Keyed by the *value* of ``BlockReason`` rather than the enum, so
#: this module stays importable from anywhere that has a reason string -- the
#: run report reads reasons off recorded observations and never holds a plan.
WORDING: dict[str, _Wording] = {
    "no_server": _Wording(
        bare=(
            "The document never says where this API lives, so there is no address "
            "to send anything to."
        ),
        named="",
        fix=(
            "Ask for the API's base URL and record it on the API screen. Nothing "
            "here can run until one is written down, and guessing one is how you "
            "get 404 on every endpoint at once."
        ),
        audience=Audience.PROVIDER,
    ),
    "host_not_allowed": _Wording(
        bare="The base URL points somewhere this workspace has not approved.",
        named="The base URL points at {subjects}, which this workspace has not approved.",
        fix=(
            "Add the host on the API screen, deliberately. The allow-list is what "
            "stops a run reaching somewhere nobody meant it to."
        ),
        audience=Audience.OPERATOR,
        subject_noun="hosts",
    ),
    "missing_credentials": _Wording(
        bare=(
            "This API requires a credential, and nothing is stored at the reference "
            "it names."
        ),
        named="This API requires a credential, and nothing is stored at {subjects}.",
        fix=(
            "Store the key if you hold it. If you do not, this is a request to "
            "whoever owns the account with the provider — they need to issue one."
        ),
        audience=Audience.OPERATOR,
        subject_noun="credential references",
    ),
    "credential_unresolved": _Wording(
        # Never an absence. The one sentence in this table that exists because
        # of Findings 0007 rather than in spite of it.
        bare=(
            "The credential store could not be reached, so whether a credential "
            "exists is unknown — not known to be missing."
        ),
        named=(
            "The credential store could not be reached, so whether a credential "
            "exists at {subjects} is unknown — not known to be missing."
        ),
        fix=(
            "Ask whoever runs the secret store why it cannot be reached. Do not add "
            "a key on the strength of this message: one may already be there."
        ),
        audience=Audience.PLATFORM,
        subject_noun="credential references",
    ),
    "missing_required_parameter": _Wording(
        bare=(
            "The specification marks a parameter required and publishes no example, "
            "default or enum to draw a value from."
        ),
        named=(
            "Needs a value for {subjects}, which the specification marks required "
            "and publishes no example, default or enum to draw one from."
        ),
        fix=(
            "Set the value on the endpoint, or ask whoever knows the data what a "
            "valid one looks like. The document does not say."
        ),
        audience=Audience.OPERATOR,
        subject_noun="parameters",
    ),
    "unresolved_path_variable": _Wording(
        bare="The path has a variable in it that no value is configured for.",
        named="No value is configured for {subjects}, which the path requires.",
        fix="Set it on the endpoint, or supply it when you run.",
        audience=Audience.OPERATOR,
        subject_noun="path variables",
    ),
    "unresolved_dependency": _Wording(
        bare=(
            "A value here exists only in another endpoint's response, so no amount "
            "of reading the specification produces it."
        ),
        named=(
            "A value here comes from {subjects}, so no amount of reading the "
            "specification produces it."
        ),
        fix=(
            "Run that endpoint first and supply the value by hand. Forge API does "
            "not chain requests on its own."
        ),
        audience=Audience.OPERATOR,
        subject_noun="source endpoints",
    ),
    "method_not_allowed": _Wording(
        bare="Forge API sends only read methods to this API, and this endpoint's is not one.",
        named="Forge API sends only read methods to this API, and {subjects} is not one.",
        # Deliberately not "permit it on the API screen": for an API whose
        # environment is `production` the corpus loader refuses `write_methods`
        # outright, so there is no screen on which that could be permitted, and
        # a sentence offering one would send somebody looking for a control that
        # cannot exist. What the rule does not model is a POST that *reads* -- a
        # search -- and saying so is more useful than a fix that is not one.
        fix=(
            "GET, HEAD and OPTIONS are sent to any API; anything else only to one "
            "whose environment is a sandbox or a simulator, which declares it in "
            "api.yaml. Against a production API it is refused outright — that is the "
            "rule that keeps Forge API from changing somebody's data, and nothing on "
            "this screen relaxes it."
        ),
        # Not the operator: against a production API this is refused at load
        # time, so "who can fix this: you" would sit beside a sentence saying
        # nobody can. A POST is the one exception, and it has its own wording
        # below -- with the operator back as its audience, because there they
        # really can act.
        audience=Audience.PLATFORM,
        subject_noun="methods",
    ),
    "disabled": _Wording(
        bare="Somebody turned this endpoint off.",
        named="Somebody turned this endpoint off: {subjects}.",
        # The corpus records *that* an endpoint is off and not when or by whom.
        # Saying "and when" here would be inventing a fact, which is the one
        # thing these sentences exist to avoid.
        fix=(
            "Whoever disabled it knows why. The corpus records that it is off and "
            "neither when nor by whom, so that part is a question for the team."
        ),
        audience=Audience.OPERATOR,
        subject_noun="patterns",
    ),
}


def name_list(subjects: tuple[str, ...] | list[str], *, limit: int = NAMED_LIMIT) -> str:
    """``a``, ``a and b``, ``a, b and c``, ``a, b, c, d and 12 more``."""
    names = [s for s in subjects if s]
    if not names:
        return ""
    shown, rest = names[:limit], len(names) - limit
    if rest > 0:
        return ", ".join(shown) + f" and {rest} more"
    if len(shown) == 1:
        return shown[0]
    return ", ".join(shown[:-1]) + f" and {shown[-1]}"


@dataclass(frozen=True)
class Diagnosis:
    """A block reason said out loud, with its subject and its recipient."""

    reason: str
    sentence: str
    fix: str
    audience: Audience
    subjects: tuple[str, ...] = ()
    subject_noun: str = "subjects"

    @property
    def audience_label(self) -> str:
        return AUDIENCE_LABEL[self.audience]

    def to_json(self) -> dict[str, Any]:
        return {
            "reason": self.reason,
            "sentence": self.sentence,
            "fix": self.fix,
            "audience": str(self.audience),
            "audience_label": self.audience_label,
            "subjects": list(self.subjects),
            "subject_noun": self.subject_noun,
        }


#: The one reason whose next action depends on *which* subject it names.
#:
#: Every other row in the table is one sentence for one state. A refused method
#: is two: a DELETE against a production API is refused at load time and nobody
#: on this screen can change that, while a POST may be a *search* -- and since
#: Proposal 0015 §7 question 3 an operator can say so on the endpoint, in a
#: reason somebody else can later weigh. Two different next actions and two
#: different people, which is the distinction this whole module exists to keep,
#: so it is worth the one special case rather than a sentence that hedges
#: between them.
_READS_DESPITE_METHOD = _Wording(
    bare="Forge API sends only read methods to this API, and POST is not one.",
    named="Forge API sends only read methods to this API, and {subjects} is not one.",
    fix=(
        "If this POST writes, that is the end of it: Forge API does not send write "
        "methods to a production API. If it *reads* — a search whose filter does not "
        "fit in a query string — say so on this endpoint, in a sentence explaining "
        "why. Nothing here can check that claim, which is why it is recorded with "
        "your name against it and why it buys this one endpoint's POST and no other "
        "method."
    ),
    audience=Audience.OPERATOR,
    subject_noun="methods",
)


def explain(reason: str, subjects: tuple[str, ...] | list[str] = ()) -> Diagnosis:
    """The sentence for ``reason``, naming ``subjects`` when there are any.

    An unrecognised reason is not an error and does not raise. A new blocker
    added to the planner without a row here should read badly, not crash the
    screen that was trying to be helpful about it -- so it falls through to its
    own slug, and the missing row is visible rather than fatal.
    """
    named = name_list(subjects)
    wording = WORDING.get(str(reason))
    if str(reason) == "method_not_allowed" and "POST" in {
        str(s).upper() for s in subjects
    }:
        wording = _READS_DESPITE_METHOD
    if wording is None:
        return Diagnosis(
            reason=str(reason),
            sentence=(
                f"The planner refuses this, and reports {reason!r}. That reason has "
                f"no explanation written for it yet."
            ),
            fix="Report this: a blocker reached a screen before its wording did.",
            audience=Audience.PLATFORM,
            subjects=tuple(subjects),
        )
    sentence = (
        wording.named.format(subjects=named)
        if (named and wording.named)
        else wording.bare
    )
    return Diagnosis(
        reason=str(reason),
        sentence=sentence,
        fix=wording.fix,
        audience=wording.audience,
        subjects=tuple(subjects),
        subject_noun=wording.subject_noun,
    )
