package com.acadence.controller;

import com.acadence.dto.request.RegisterUserRequest;
import com.acadence.dto.response.UserResponse;
import com.acadence.service.UserService;
import jakarta.validation.Valid;
import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import com.acadence.security.JwtUserIdResolver;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/api/v1/users")
@RequiredArgsConstructor
public class UserController {

    private final UserService userService;
    private final com.acadence.service.PlatformAuthorizationService platformAuthorization;

    @GetMapping("/me/roles")
    public java.util.Map<String, Boolean> getCurrentRoles(@AuthenticationPrincipal Jwt jwt) {
        Long userId = JwtUserIdResolver.resolve(jwt);
        userService.getCurrentUser(userId); // Reject disabled or deleted accounts.
        return java.util.Map.of("admin", platformAuthorization.isAdmin(userId));
    }

    @GetMapping("/me")
    public ResponseEntity<UserResponse> getCurrentUser(@AuthenticationPrincipal Jwt jwt) {
        return ResponseEntity.ok(userService.getCurrentUser(JwtUserIdResolver.resolve(jwt)));
    }

    @PostMapping("/register")
    public ResponseEntity<UserResponse> registerStudent(
            @Valid @RequestBody RegisterUserRequest request) {

        UserResponse response = userService.registerStudent(request);

        return ResponseEntity
                .status(HttpStatus.CREATED)
                .body(response);
    }
}
