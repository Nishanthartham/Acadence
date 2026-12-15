package com.acadence.security;

import jakarta.servlet.http.HttpServletRequest;
import org.springframework.http.ResponseCookie;

public final class SessionCookie {
    public static final String NAME = "ACADENCE_SESSION";
    private SessionCookie() {}
    public static String token(HttpServletRequest request) {
        if (request.getCookies() != null) for (var cookie : request.getCookies())
            if (NAME.equals(cookie.getName())) return cookie.getValue();
        return null;
    }
    public static ResponseCookie create(String token, long seconds, boolean secure) {
        return ResponseCookie.from(NAME, token).httpOnly(true).secure(secure)
                .sameSite("Lax").path("/api").maxAge(seconds).build();
    }
}
