# Acadence Spring Boot backend

Java 21 / Spring Boot 4.1.1. This module owns authentication, users, courses, offerings, memberships, platform roles, Flyway migrations, and the same-origin assistant gateway and browser UI.

See the [repository README](../README.md) for local startup, keys, Docker Compose, administrator setup, Canvas/model configuration, and test prerequisites. Existing course/security architecture notes remain under `docs/`.

Run `./mvnw test` with Java 21. Database-backed startup tests are opt-in using `ACADENCE_FULL_STACK_TEST=true`; repository integration tests use the dedicated `ACADENCE_TEST_DATABASE_*` variables.
