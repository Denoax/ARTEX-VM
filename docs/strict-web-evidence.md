# Strict web evidence tasks

The task form has **Require captured proof for web findings**. The matching API
field is `strict_web_evidence: true` on `POST /api/tasks`. It is off by default
and stored with the task origin, including in task archives.

For an enabled task, `report_finding` requires:

- `observed_impact`: a concrete positive effect visible in the cited response;
- `traffic_refs`: at least one real proof or verification exchange owned by the
  same task, with traffic binding available;
- any explicit `asset_ids` to be in that task's asset scope.

For HTTP service and endpoint assets, including a service inherited from the
current intent, a proof or verification exchange must also match the asset
URL's scheme, host, and port. Other asset types have only the task-scope check.
When an intent names multiple assets and the model omits `asset_ids`, the
handler selects one service only if every cited proof uses the same authority
and exactly one scoped service in that intent matches it.

The handler refuses a rejected lead, a missing impact statement, absent or
foreign proof traffic, and an out-of-scope asset before saving a finding. Its
existing class-specific impact checks still apply. For CWE-209 stack-disclosure
claims, a plain HTTP 500 is insufficient; a cited error response must show an
internal absolute stack path with a line number. If the local model omits
`observed_impact` for this class, the handler fills that one statement only when
the response oracle verifies the path and line number. It does not accept a
capability grant from a path disclosure. Other information disclosures need
independent review. Rejected or incomplete leads belong in `record_fact`.

For CWE-209, strict tasks suppress a second finding in the same task when its
proof has the same HTTP authority and first application stack frame as a
previous active finding. The new traffic is attached to that finding. This
check runs even if the model sets `force_register`; different frames remain
separate findings. A report with a verified asset anchor is not merged into an
older finding that lacks that anchor.

If a strict-task worker ends a text turn by promising to record a fact or report
a finding without calling either tool, the worker receives a bounded writeback
reminder in the same intent. A normal conclusion does not trigger it. This is a
recovery prompt, not a substitute for an actual graph write.

This gate proves that task-owned traffic was cited and checks a few recognized
impact classes. It does not verify every possible vulnerability claim. HTTP
method and exact port limits in task prose are not yet hard tool-layer rules;
the sandbox egress policy currently enforces IP/domain scope.
