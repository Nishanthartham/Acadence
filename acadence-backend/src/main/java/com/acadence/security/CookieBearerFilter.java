package com.acadence.security;

import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletRequestWrapper;
import jakarta.servlet.http.HttpServletResponse;
import org.springframework.web.filter.OncePerRequestFilter;
import java.io.IOException;
import java.util.Set;

/** Convert cookie credentials only AFTER CSRF verification. Resource-server bearer
 * exemptions must see the original request, never an automatically attached cookie. */
public final class CookieBearerFilter extends OncePerRequestFilter {
    @Override
    protected void doFilterInternal(HttpServletRequest request, HttpServletResponse response,
            FilterChain chain) throws ServletException, IOException {
        String token = SessionCookie.token(request);
        if (request.getHeader("Authorization") != null || token == null || token.isBlank()
                || Set.of("/api/v1/auth/csrf", "/api/v1/auth/session", "/api/v1/auth/logout").contains(request.getRequestURI())) {
            chain.doFilter(request, response);
            return;
        }
        chain.doFilter(new HttpServletRequestWrapper(request) {
            @Override public String getHeader(String name) {
                return "Authorization".equalsIgnoreCase(name) ? "Bearer " + token : super.getHeader(name);
            }
        }, response);
    }
}
