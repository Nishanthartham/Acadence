package com.acadence.controller;

import com.acadence.service.CourseAuthorizationService;
import org.junit.jupiter.api.Test;
import org.springframework.security.access.AccessDeniedException;
import org.springframework.security.oauth2.jwt.Jwt;
import java.time.Instant;
import static org.assertj.core.api.Assertions.*;
import static org.mockito.Mockito.*;

class AssistantControllerTest {
    private Jwt token() {
        return Jwt.withTokenValue("verified-token").header("alg", "RS256").subject("7")
                .issuedAt(Instant.now()).expiresAt(Instant.now().plusSeconds(60)).build();
    }
    @Test void rejectsMembershipBeforeCallingRag() {
        var authorization = mock(CourseAuthorizationService.class);
        doThrow(new AccessDeniedException("denied")).when(authorization).requireMembership(7L, 42L);
        var controller = new AssistantController(authorization, "http://127.0.0.1:1");
        assertThatThrownBy(() -> controller.query(token(), 42L, "{}"))
                .isInstanceOf(AccessDeniedException.class);
        verify(authorization).requireMembership(7L,42L);
    }
    @Test void upstreamUnavailableReturnsSafe503() {
        var authorization = mock(CourseAuthorizationService.class);
        var controller = new AssistantController(authorization, "http://127.0.0.1:1");
        var response = controller.query(token(),42L,"{}");
        assertThat(response.getStatusCode().value()).isEqualTo(503);
        assertThat(response.getBody()).contains("unavailable").doesNotContain("verified-token");
    }
    @Test void workspaceSyncAndStatusForwardWithoutRequiringAnExistingCourse() throws Exception {
        var server = com.sun.net.httpserver.HttpServer.create(new java.net.InetSocketAddress("127.0.0.1", 0), 0);
        var paths = new java.util.concurrent.CopyOnWriteArrayList<String>();
        server.createContext("/rag/canvas", exchange -> {
            paths.add(exchange.getRequestURI().getPath());
            assertThat(exchange.getRequestHeaders().getFirst("Authorization")).isEqualTo("Bearer verified-token");
            byte[] response = "{\"status\":\"queued\"}".getBytes(java.nio.charset.StandardCharsets.UTF_8);
            exchange.sendResponseHeaders(exchange.getRequestMethod().equals("POST") ? 202 : 200, response.length);
            exchange.getResponseBody().write(response);
            exchange.close();
        });
        server.start();
        try {
            var authorization = mock(CourseAuthorizationService.class);
            var controller = new AssistantController(authorization, "http://127.0.0.1:" + server.getAddress().getPort());
            assertThat(controller.syncWorkspace(token(), "{\"canvas_token\":\"fixture-only\"}").getStatusCode().value()).isEqualTo(202);
            var job = java.util.UUID.randomUUID();
            assertThat(controller.syncStatus(token(), job).getStatusCode().value()).isEqualTo(200);
            assertThat(paths).containsExactly("/rag/canvas/sync", "/rag/canvas/jobs/" + job);
            verifyNoInteractions(authorization);
        } finally {
            server.stop(0);
        }
    }
}
