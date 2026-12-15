CREATE TABLE canvas_accounts (
 owner_id BIGINT NOT NULL REFERENCES users(user_id), origin TEXT NOT NULL,
 canvas_user_id BIGINT NOT NULL, PRIMARY KEY(owner_id,origin)
);
CREATE TABLE canvas_courses (
 origin TEXT NOT NULL, canvas_course_id BIGINT NOT NULL,
 offering_id BIGINT NOT NULL UNIQUE REFERENCES course_offerings(offering_id),
 course_code TEXT NOT NULL, term_name TEXT, PRIMARY KEY(origin,canvas_course_id)
);
CREATE TABLE canvas_enrollments (
 owner_id BIGINT NOT NULL REFERENCES users(user_id),
 offering_id BIGINT NOT NULL REFERENCES course_offerings(offering_id),
 active BOOLEAN NOT NULL DEFAULT true, grades JSONB NOT NULL DEFAULT '[]',
 last_synced_at TIMESTAMPTZ, PRIMARY KEY(owner_id,offering_id)
);
CREATE TABLE canvas_assignments (
 owner_id BIGINT NOT NULL REFERENCES users(user_id),
 offering_id BIGINT NOT NULL REFERENCES course_offerings(offering_id),
 assignment_id BIGINT NOT NULL, data JSONB NOT NULL,
 updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 PRIMARY KEY(owner_id,offering_id,assignment_id)
);
CREATE TABLE canvas_sync_jobs (
 job_id UUID PRIMARY KEY, owner_id BIGINT NOT NULL REFERENCES users(user_id),
 status TEXT NOT NULL CHECK(status IN ('queued','running','completed','partial','failed')),
 progress TEXT NOT NULL DEFAULT 'Waiting to start', result JSONB,
 error TEXT, created_at TIMESTAMPTZ NOT NULL DEFAULT now(), completed_at TIMESTAMPTZ
);
CREATE UNIQUE INDEX canvas_one_active_job ON canvas_sync_jobs(owner_id) WHERE status IN ('queued','running');
