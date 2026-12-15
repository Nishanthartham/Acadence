package com.acadence.controller;

import com.acadence.service.UserService;
import com.acadence.service.PlatformAuthorizationService;
import org.junit.jupiter.api.Test;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.security.access.AccessDeniedException;
import static org.assertj.core.api.Assertions.*;
import static org.mockito.Mockito.*;

class UserRolesTest {
    private final UserService users = mock(UserService.class);
    private final PlatformAuthorizationService roles = mock(PlatformAuthorizationService.class);
    private final UserController controller = new UserController(users, roles);
    private final Jwt jwt = Jwt.withTokenValue("test").header("alg","RS256").subject("2").build();

    @Test void returnsCurrentDatabaseRoleForAuthenticatedUser() {
        when(roles.isAdmin(2L)).thenReturn(true, false);
        assertThat(controller.getCurrentRoles(jwt)).containsEntry("admin", true);
        assertThat(controller.getCurrentRoles(jwt)).containsEntry("admin", false);
        verify(users,times(2)).getCurrentUser(2L);
    }
    @Test void disabledUserCannotReadRoles() {
        when(users.getCurrentUser(2L)).thenThrow(new AccessDeniedException("disabled"));
        assertThatThrownBy(() -> controller.getCurrentRoles(jwt)).isInstanceOf(AccessDeniedException.class);
        verifyNoInteractions(roles);
    }
}
