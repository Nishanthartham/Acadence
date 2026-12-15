-- Run with psql -v email='your-registered-email@example.edu' -f scripts/promote-admin.sql
-- This is an explicit operator action; registration never grants administrative roles.
INSERT INTO user_platform_roles(user_id,role)
SELECT user_id,'ACADENCE_ADMIN' FROM users WHERE email=:'email' AND account_status='ACTIVE'
ON CONFLICT(user_id,role) DO NOTHING;
