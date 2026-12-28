-- Guest-local PAM users have no ARTEX password. The guest OS account is
-- verified by the opt-in PAM bridge before ARTEX issues a session.
ALTER TABLE users DROP CONSTRAINT users_source_valid;
ALTER TABLE users ADD CONSTRAINT users_source_valid
    CHECK (source IN ('local', 'oidc', 'saml', 'ldap', 'scim', 'pam'));
