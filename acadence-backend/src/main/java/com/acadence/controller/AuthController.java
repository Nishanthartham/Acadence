package com.acadence.controller;

import com.acadence.dto.request.LoginRequest;
import com.acadence.dto.response.LoginResponse;
import com.acadence.service.AuthService;
import jakarta.validation.Valid;
import lombok.RequiredArgsConstructor;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/api/v1/auth")
@RequiredArgsConstructor
public class AuthController {

    private final AuthService authService;

    @org.springframework.beans.factory.annotation.Value("${acadence.session.secure:false}")
    private boolean secureCookie;

    @org.springframework.web.bind.annotation.GetMapping("/csrf")
    public java.util.Map<String, String> csrf(org.springframework.security.web.csrf.CsrfToken csrf) {
        return java.util.Map.of("token", csrf.getToken(), "headerName", csrf.getHeaderName());
    }

    @PostMapping("/session")
    public ResponseEntity<java.util.Map<String, Object>> session(
            @Valid @RequestBody LoginRequest request, jakarta.servlet.http.HttpServletRequest http) {
        LoginResponse login = authService.login(request);
        return ResponseEntity.ok().header("Set-Cookie", com.acadence.security.SessionCookie
                .create(login.accessToken(), login.expiresIn(), secureCookie || http.isSecure()).toString())
                .body(java.util.Map.of("userId", login.userId(), "expiresIn", login.expiresIn()));
    }

    @PostMapping("/logout")
    public ResponseEntity<Void> logout(jakarta.servlet.http.HttpServletRequest http) {
        return ResponseEntity.noContent().header("Set-Cookie", com.acadence.security.SessionCookie
                .create("", 0, secureCookie || http.isSecure()).toString()).build();
    }

    @PostMapping("/login")
    public ResponseEntity<LoginResponse> login(@Valid @RequestBody LoginRequest request) {
        return ResponseEntity.ok(authService.login(request));
    }
}
