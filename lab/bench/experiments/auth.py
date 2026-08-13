"""What does this endpoint do without a credential, and with a wrong one?

Three states at most, and never more: the configured credential, no credential,
and exactly one deliberately-invalid credential. The invalid one is a fixed
constant defined in ``lab.runtime.auth`` -- never a generated string, never a
second guess -- so nothing this experiment does can resemble credential
enumeration, and a recorded interaction visibly contains nothing real.

The interesting result is often the disagreement: an endpoint whose
specification declares a security requirement and which answers 200 without one
has told us its documentation is aspirational. That is recorded as two observed
statuses, not as a verdict about the documentation.
"""

from __future__ import annotations

from typing import Any

from lab.bench.evidence import Observation, ObservationStatus
from lab.bench.experiments.base import Bench, CredentialState
from lab.bench.experiments.registry import register
from lab.bench.model import EndpointDefinition


class AuthenticationBehaviour:
    id = "auth"
    title = "Behaviour with, without, and with a wrong credential"
    hypothesis = "The endpoint enforces the authentication its specification declares."
    requires_runtime = True

    def applicable(
        self, endpoint: EndpointDefinition, settings: dict[str, Any] | None = None
    ) -> tuple[bool, str]:
        return True, ""

    def run(self, bench: Bench) -> Observation:
        observation = bench.observation(
            self.id,
            self.hypothesis,
            design="differential probe over credential states; one invalid credential, fixed",
        )
        declared = bench.endpoint.declared.authentication
        observation.findings["declared"] = (
            "unknown" if not declared.known else {"value": declared.value, "basis": declared.basis}
        )

        configured = bench.auth.available()
        observation.findings["credential_configured"] = configured
        observation.findings["auth_mode"] = str(bench.spec.auth.mode)

        states = [CredentialState.ABSENT]
        if configured:
            states.insert(0, CredentialState.VALID)
            states.append(CredentialState.INVALID)
        elif bench.spec.auth.mode != "none":
            # No real credential to compare against. The unauthenticated
            # response is still worth characterising, and an invalid credential
            # distinguishes "rejects bad keys" from "ignores the key entirely".
            states.append(CredentialState.INVALID)
            observation.note(
                f"NO CREDENTIAL: ${bench.spec.auth.env_var} is not set, so the authenticated "
                f"case was not probed at all. Everything below describes this API *without* a "
                f"credential, and says nothing about how it behaves with one"
            )

        results: dict[str, object] = {}
        for state in states:
            # ``with_credential`` clears a missing-credential block for the
            # non-VALID states, because sending without a key is exactly the
            # probe. Any other blocker survives and stops this state.
            plan = bench.plan(credential=state).with_credential(state)
            if not plan.executable:
                observation.record_plan(plan, bench.recorder.redactor)
                observation.note(f"{state}: not plannable ({plan.detail})")
                continue
            interaction = bench.send(plan, observation)
            if interaction is None:
                break
            status = bench.status_of(interaction)
            results[str(state)] = status
            observation.note(f"credential={state}: HTTP {status}")

        observation.findings["status_by_credential"] = results
        if not results:
            return observation.inconclusive("no probe could be sent")

        distinct = {s for s in results.values() if s is not None}
        observation.findings["discriminates"] = len(distinct) > 1

        absent_status = results.get(str(CredentialState.ABSENT))
        if absent_status is not None and 200 <= absent_status < 300:
            observation.note(
                "the endpoint answered without a credential. Whether that is intended, "
                "rate-limited, or a subset of the authenticated response is not established "
                "by this observation"
            )
            if declared.known and declared.value != "none":
                observation.note(
                    f"NOTE: the specification declares {declared.value!r} on basis "
                    f"'{declared.basis}', and the unauthenticated request succeeded. "
                    f"Both facts are recorded; neither is resolved here"
                )
                observation.findings["declared_disagrees_with_observed"] = True

        if len(distinct) == 1 and len(results) > 1:
            observation.note(
                "every credential state produced the same status: this endpoint does not "
                "discriminate on the credential we varied"
            )
        return observation.finish(ObservationStatus.COMPLETED)


register(AuthenticationBehaviour())
