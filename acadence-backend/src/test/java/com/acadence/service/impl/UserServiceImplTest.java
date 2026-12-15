package com.acadence.service.impl;

import com.acadence.dto.response.UserResponse;
import com.acadence.enums.AccountStatus;
import com.acadence.exception.UserNotFoundException;
import com.acadence.mapper.UserMapper;
import com.acadence.model.User;
import com.acadence.repository.UserRepository;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.InjectMocks;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.security.access.AccessDeniedException;
import org.springframework.security.crypto.password.PasswordEncoder;

import java.time.Instant;
import java.util.Optional;

import static org.assertj.core.api.Assertions.*;
import static org.mockito.Mockito.*;

@ExtendWith(MockitoExtension.class)
class UserServiceImplTest {
    @Mock UserRepository userRepository;
    @Mock UserMapper userMapper;
    @Mock PasswordEncoder passwordEncoder;
    @InjectMocks UserServiceImpl service;

    private final com.acadence.dto.request.RegisterUserRequest registration =
            new com.acadence.dto.request.RegisterUserRequest("Alex", "alex@example.com", "SecurePass123!");

    @Test
    void registrationRejectsExistingEmailWithoutSavingOrHashing() {
        when(userRepository.existsByEmail(registration.email())).thenReturn(true);
        assertThatThrownBy(() -> service.registerStudent(registration))
                .isInstanceOf(com.acadence.exception.DuplicateEmailException.class);
        verify(userRepository, never()).saveAndFlush(any());
        verifyNoInteractions(passwordEncoder, userMapper);
    }

    @Test
    void registrationHashesPasswordAndCreatesActiveUser() {
        when(passwordEncoder.encode(registration.password())).thenReturn("hashed-password");
        when(userRepository.saveAndFlush(any(User.class))).thenAnswer(invocation -> invocation.getArgument(0));
        service.registerStudent(registration);
        var saved = org.mockito.ArgumentCaptor.forClass(User.class);
        verify(userRepository).saveAndFlush(saved.capture());
        assertThat(saved.getValue().getEmail()).isEqualTo(registration.email());
        assertThat(saved.getValue().getPasswordHash()).isEqualTo("hashed-password");
        assertThat(saved.getValue().getAccountStatus()).isEqualTo(AccountStatus.ACTIVE);
        verify(userMapper).toResponse(saved.getValue());
    }

    @Test
    void concurrentDuplicateIsTranslatedButOtherIntegrityErrorsAreNot() {
        var constraint = mock(org.hibernate.exception.ConstraintViolationException.class);
        when(constraint.getConstraintName()).thenReturn("users_email_key");
        var duplicate = new org.springframework.dao.DataIntegrityViolationException("duplicate", constraint);
        when(userRepository.saveAndFlush(any(User.class))).thenThrow(duplicate);
        assertThatThrownBy(() -> service.registerStudent(registration))
                .isInstanceOf(com.acadence.exception.DuplicateEmailException.class);
        when(constraint.getConstraintName()).thenReturn("different_constraint");
        assertThatThrownBy(() -> service.registerStudent(registration)).isSameAs(duplicate);
        verifyNoInteractions(userMapper);
    }

    @Test
    void currentUserLoadsAndMapsActiveUser() {
        User user = mock(User.class);
        UserResponse response = new UserResponse(101L, "Alex", "alex@example.com", AccountStatus.ACTIVE, Instant.now());
        when(userRepository.findById(101L)).thenReturn(Optional.of(user));
        when(user.getAccountStatus()).thenReturn(AccountStatus.ACTIVE);
        when(userMapper.toResponse(user)).thenReturn(response);

        assertThat(service.getCurrentUser(101L)).isSameAs(response);
        verify(userMapper).toResponse(user);
        verifyNoInteractions(passwordEncoder);
    }

    @Test
    void deletedUserFailsWithoutMapping() {
        when(userRepository.findById(101L)).thenReturn(Optional.empty());
        assertThatThrownBy(() -> service.getCurrentUser(101L)).isInstanceOf(UserNotFoundException.class);
        verifyNoInteractions(userMapper);
    }

    @Test
    void disabledUserFailsWithoutMapping() {
        User user = mock(User.class);
        when(userRepository.findById(101L)).thenReturn(Optional.of(user));
        when(user.getAccountStatus()).thenReturn(AccountStatus.DISABLED);
        assertThatThrownBy(() -> service.getCurrentUser(101L)).isInstanceOf(AccessDeniedException.class);
        verifyNoInteractions(userMapper);
    }
}
