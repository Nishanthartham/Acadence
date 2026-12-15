package com.acadence.exception;

public class DuplicateEmailException extends RuntimeException {

    public DuplicateEmailException() {
        super("Email is already registered. Sign in or use a different email address.");
    }
}
