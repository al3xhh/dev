# Local configuration

Machine-specific notification destinations belong outside the public repository and outside run state.

Use this optional file:

```text
~/.config/pr-autopilot/config.json
```

Example shape:

```json
{
  "pass_notification_destination": "<local messaging destination>"
}
```

Keep the file owner-readable only. Do not copy its value into an authorization contract, tracked file, run record, test fixture, or review artifact.

A technical-PASS notification may be sent only when all of these are true:

- the approved contract sets `post_pass_notification` to `true`;
- the local configuration exists and contains a nonempty destination;
- the available messaging integration can resolve that exact destination;
- the message contains no credentials, private evidence, raw logs, or sensitive payloads.

After technical PASS is durably recorded, acquire the state helper's one-shot `notification-claim` immediately before sending. Complete the claim as `sent` or `failed`; never retry a claimed notification automatically because a crash can make delivery ambiguous. The claim stores no destination.

Send one concise message with the pull request link, tested head, and technical-PASS result. If configuration is absent or invalid, do not claim or send. If the send fails after a claim, preserve the PASS verdict, mark the claim failed, and report the notification failure to the user.
