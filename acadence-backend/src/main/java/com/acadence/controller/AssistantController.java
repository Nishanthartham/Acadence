package com.acadence.controller;

import com.acadence.security.JwtUserIdResolver;
import com.acadence.service.CourseAuthorizationService;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.*;
import org.springframework.http.client.JdkClientHttpRequestFactory;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientException;
import org.springframework.web.server.ResponseStatusException;
import java.net.http.HttpClient;
import java.time.Duration;
import java.util.UUID;
import lombok.extern.slf4j.Slf4j;

/** Same-origin gateway; Python independently validates the forwarded JWT and live membership. */
@Slf4j
@RestController
@RequestMapping("/api/v1/assistant")
public class AssistantController {
    private final CourseAuthorizationService authorization;
    private final RestClient client;

    public AssistantController(CourseAuthorizationService authorization,
            @Value("${acadence.rag.url:http://localhost:8000}") String url) {
        this.authorization = authorization;
        var factory = new JdkClientHttpRequestFactory(HttpClient.newBuilder()
                .connectTimeout(Duration.ofSeconds(5)).build());
        factory.setReadTimeout(Duration.ofMinutes(5));
        client = RestClient.builder().baseUrl(url).requestFactory(factory).build();
        log.info("Assistant RAG gateway initialized with base URL {}", url);
    }

    private ResponseEntity<String> forward(Jwt jwt, Long offering, HttpMethod method, String path, String body) {
        Long user = JwtUserIdResolver.resolve(jwt);
        if (offering != null) authorization.requireMembership(user, offering);
        if (body != null && body.length() > 21_100_000)
            throw new ResponseStatusException(HttpStatus.PAYLOAD_TOO_LARGE);
        long started = System.nanoTime();
        try {
            var request = client.method(method).uri(path)
                    .header(HttpHeaders.AUTHORIZATION, "Bearer " + jwt.getTokenValue())
                    .contentType(MediaType.APPLICATION_JSON);
            if (body != null) request.body(body);
            ResponseEntity<String> response = request.exchange((req, upstream) -> ResponseEntity.status(upstream.getStatusCode())
                    .contentType(MediaType.APPLICATION_JSON)
                    .body(new String(upstream.getBody().readAllBytes(), java.nio.charset.StandardCharsets.UTF_8)));
            log.info("RAG call completed method={} path={} user={} offering={} status={} durationMs={}",
                    method, path, user, offering, response.getStatusCode().value(),
                    Duration.ofNanos(System.nanoTime() - started).toMillis());
            return response;
        } catch (RestClientException exception) {
            log.error("RAG call failed method={} path={} user={} offering={} durationMs={} error={}",
                    method, path, user, offering,
                    Duration.ofNanos(System.nanoTime() - started).toMillis(),
                    exception.getClass().getSimpleName(), exception);
            return ResponseEntity.status(HttpStatus.SERVICE_UNAVAILABLE).contentType(MediaType.APPLICATION_JSON)
                    .body("{\"detail\":\"Assistant service unavailable. Please retry later.\"}");
        }
    }

    @PostMapping("/canvas/sync")
    public ResponseEntity<String> syncWorkspace(@AuthenticationPrincipal Jwt jwt, @RequestBody String body) {
        return forward(jwt, null, HttpMethod.POST, "/rag/canvas/sync", body);
    }
    @GetMapping("/canvas/jobs/{job}")
    public ResponseEntity<String> syncStatus(@AuthenticationPrincipal Jwt jwt, @PathVariable UUID job) {
        return forward(jwt, null, HttpMethod.GET, "/rag/canvas/jobs/" + job, null);
    }
    @GetMapping("/{offering}/records")
    public ResponseEntity<String> records(@AuthenticationPrincipal Jwt jwt, @PathVariable Long offering) {
        return forward(jwt, offering, HttpMethod.GET, "/rag/" + offering + "/records", null);
    }
    @GetMapping("/canvas/instance")
    public ResponseEntity<String> canvasInstance(@AuthenticationPrincipal Jwt jwt) {
        return forward(jwt, null, HttpMethod.GET, "/rag/canvas/instance", null);
    }
    @GetMapping("/offerings")
    public ResponseEntity<String> offerings(@AuthenticationPrincipal Jwt jwt) {
        return forward(jwt, null, HttpMethod.GET, "/rag/offerings", null);
    }
    @GetMapping("/{offering}/resources")
    public ResponseEntity<String> resources(@AuthenticationPrincipal Jwt jwt, @PathVariable Long offering) {
        return forward(jwt, offering, HttpMethod.GET, "/rag/" + offering + "/resources", null);
    }
    @PostMapping("/{offering}/ingest")
    public ResponseEntity<String> ingest(@AuthenticationPrincipal Jwt jwt, @PathVariable Long offering, @RequestBody String body) {
        return forward(jwt, offering, HttpMethod.POST, "/rag/" + offering + "/ingest", body);
    }
    @PostMapping("/{offering}/query")
    public ResponseEntity<String> query(@AuthenticationPrincipal Jwt jwt, @PathVariable Long offering, @RequestBody String body) {
        return forward(jwt, offering, HttpMethod.POST, "/rag/" + offering + "/query", body);
    }
    @PostMapping("/{offering}/canvas/sync")
    public ResponseEntity<String> sync(@AuthenticationPrincipal Jwt jwt, @PathVariable Long offering, @RequestBody String body) {
        return forward(jwt, offering, HttpMethod.POST, "/rag/" + offering + "/canvas/sync", body);
    }
    @DeleteMapping("/{offering}/resources/{resource}")
    public ResponseEntity<String> delete(@AuthenticationPrincipal Jwt jwt, @PathVariable Long offering, @PathVariable UUID resource) {
        return forward(jwt, offering, HttpMethod.DELETE, "/rag/" + offering + "/resources/" + resource, null);
    }
    @GetMapping("/{offering}/jobs/{job}")
    public ResponseEntity<String> job(@AuthenticationPrincipal Jwt jwt, @PathVariable Long offering, @PathVariable UUID job) {
        return forward(jwt, offering, HttpMethod.GET, "/rag/" + offering + "/jobs/" + job, null);
    }
}
