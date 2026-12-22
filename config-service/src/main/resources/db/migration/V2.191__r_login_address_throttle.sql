-- Theme R: the per-source-address sign-in throttle counts recent failures by source address.
CREATE INDEX idx_login_events_source on login_events (source_address, occurred_at);
