package com.stellar.auth;

import com.stellar.dto.MallUserLoginDTO;
import com.stellar.entity.MallUser;
import com.stellar.exception.LoginFailedException;
import com.stellar.mapper.MallUserMapper;
import com.stellar.properties.JwtProperties;
import com.stellar.service.LoginAttemptService;
import com.stellar.service.NotificationService;
import com.stellar.service.impl.MallUserServiceImpl;
import com.stellar.vo.MallUserLoginVO;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.InjectMocks;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.ValueOperations;
import org.springframework.security.crypto.bcrypt.BCrypt;

import java.util.concurrent.TimeUnit;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.*;

/**
 * 密码登录边界测试：只认证已注册用户，不得在登录时自动建号。
 */
@ExtendWith(MockitoExtension.class)
class MallUserLoginTest {

    private static final String EMAIL = "registered@example.com";
    private static final String PASSWORD = "correct_password_123";
    private static final String SECRET = "test_user_secret_key_at_least_32_chars___";

    @Mock private MallUserMapper mallUserMapper;
    @Mock private JwtProperties jwtProperties;
    @Mock private StringRedisTemplate stringRedisTemplate;
    @Mock private ValueOperations<String, String> valueOps;
    @Mock private LoginAttemptService loginAttemptService;
    @Mock private NotificationService notificationService;

    @InjectMocks private MallUserServiceImpl userService;

    private MallUserLoginDTO dto(String email, String password) {
        MallUserLoginDTO dto = new MallUserLoginDTO();
        dto.setEmail(email);
        dto.setPassword(password);
        return dto;
    }

    private MallUser registeredUser() {
        return MallUser.builder()
                .id(300L)
                .email(EMAIL)
                .status(1)
                .password(BCrypt.hashpw(PASSWORD, BCrypt.gensalt()))
                .build();
    }

    @Test
    void login_unknownEmailShouldRejectWithoutCreatingUser() {
        when(mallUserMapper.getByEmail("new@example.com")).thenReturn(null);

        assertThrows(LoginFailedException.class,
                () -> userService.login(dto("new@example.com", "whatever_123")));

        verify(mallUserMapper, never()).insert(any(MallUser.class));
        verify(loginAttemptService).recordFailure("mall_user", "new@example.com");
        verify(loginAttemptService, never()).clearAttempts(anyString(), anyString());
    }

    @Test
    void login_wrongPasswordShouldRejectAndRecordFailure() {
        when(mallUserMapper.getByEmail(EMAIL)).thenReturn(registeredUser());

        assertThrows(LoginFailedException.class,
                () -> userService.login(dto(EMAIL, "wrong_password_456")));

        verify(mallUserMapper, never()).insert(any(MallUser.class));
        verify(loginAttemptService).recordFailure("mall_user", EMAIL);
    }

    @Test
    void login_correctPasswordShouldIssueTokens() {
        when(mallUserMapper.getByEmail(EMAIL)).thenReturn(registeredUser());
        lenient().when(jwtProperties.getUserSecretKey()).thenReturn(SECRET);
        lenient().when(jwtProperties.getUserTtl()).thenReturn(60_000L);
        lenient().when(jwtProperties.getUserRefreshTtl()).thenReturn(600_000L);
        lenient().when(stringRedisTemplate.opsForValue()).thenReturn(valueOps);

        MallUserLoginVO vo = userService.login(dto(EMAIL, PASSWORD));

        assertNotNull(vo.getToken());
        assertNotNull(vo.getRefreshToken());
        assertEquals(300L, vo.getUserId());
        verify(loginAttemptService).clearAttempts("mall_user", EMAIL);
        verify(valueOps).set(eq("refresh:mall_user:300"), anyString(), eq(600_000L), eq(TimeUnit.MILLISECONDS));
    }

    @Test
    void login_missingPasswordShouldReject() {
        assertThrows(LoginFailedException.class,
                () -> userService.login(dto(EMAIL, null)));
        verifyNoInteractions(mallUserMapper);
    }
}
