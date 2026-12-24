#!/bin/sh
# PreToolUse hook for Bash: the project owner's rule is that no command gets a long timeout.
# A call asking for more than two minutes is refused, with instructions to run it in the
# background and poll it instead. Reads the hook payload (JSON) on stdin.
exec /usr/bin/jq -c '
  (.tool_input.timeout // 0) as $t
  | if ($t | type) == "number" and $t > 120000 then
      { hookSpecificOutput: {
          hookEventName: "PreToolUse",
          permissionDecision: "deny",
          permissionDecisionReason: (
            "Refused by the project owner'"'"'s rule: never set a long timeout. This call asked for \($t) ms; the limit is 120000 ms (two minutes). "
            + "If the command can take longer than that, start it with run_in_background: true and no timeout, send its output to a log file, "
            + "and poll it with short commands every 30 to 60 seconds: read the log so far, confirm it is still making progress, and stop it yourself if it is stuck or has clearly failed. "
            + "Do not wait with a foreground sleep longer than 60 seconds. Do useful work between checks where you can."
          )
      } }
    else empty end'
