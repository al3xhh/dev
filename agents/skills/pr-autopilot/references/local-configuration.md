# Legacy local configuration

PR Autopilot no longer reads a local messaging destination or sends external notifications. User-facing questions, progress, blockers, and technical-PASS reports stay in the invoking chat.

Older state records may contain notification fields, and an existing machine may still have `~/.config/pr-autopilot/config.json`. Those artifacts are retained only for backward compatibility. Do not read the destination, enable `post_pass_notification`, invoke `notification-claim`, or send to Slack, `#ahuertas-pi`, or another external messaging service.
