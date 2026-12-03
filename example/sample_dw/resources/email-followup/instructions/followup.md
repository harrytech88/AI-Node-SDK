# Email follow-up instruction (v1.0)

Send one email, then wait for a correlated reply event. Use the execution id as
the outbound idempotency key so a retry does not send a duplicate message.
