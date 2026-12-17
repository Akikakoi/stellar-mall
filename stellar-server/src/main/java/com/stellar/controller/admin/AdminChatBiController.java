package com.stellar.controller.admin;

import com.stellar.annotation.RateLimit;
import com.stellar.annotation.RequireRole;
import com.stellar.exception.BaseException;
import com.stellar.result.Result;
import com.stellar.service.ChatBiService;
import io.swagger.annotations.Api;
import io.swagger.annotations.ApiOperation;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.util.StringUtils;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.Map;

/**
 * 管理端 AI 智能查数（ChatBI）：自然语言 → 安全 SELECT SQL → 图表 + 回答。
 */
@Slf4j
@RestController
@RequestMapping("/admin/chatbi")
@RequiredArgsConstructor
@Api(tags = "管理端：AI 智能查数")
public class AdminChatBiController {

    private final ChatBiService chatBiService;

@RequireRole({1, 2})
    // LLM 生成 SQL 按次计费且耗时数秒，限制单 IP 频次防止被刷放大成本
    @RateLimit(key = "admin-chatbi", maxRequests = 10, windowSeconds = 60)
    @PostMapping("/query")
    @ApiOperation("自然语言查数（LLM 生成 SQL 并执行，耗时较长，前端需放宽超时）")
    public Result<Map<String, Object>> query(@RequestBody Map<String, String> body) {
        String question = body == null ? null : body.get("question");
        if (!StringUtils.hasText(question)) {
            return Result.error("请输入您的问题");
        }
        if (question.trim().length() > 500) {
            return Result.error("问题过长，请控制在 500 字以内");
        }
        try {
            return Result.success(chatBiService.query(question));
        } catch (BaseException e) {
            // 校验拒绝 / 执行失败等可面向用户的提示（不含 SQL 与驱动细节）
            log.warn("[ChatBI] 查询未完成: question={}, msg={}", question, e.getMessage());
            return Result.error(e.getMessage());
        } catch (Exception e) {
            // 其余异常可能含内部细节，只记录日志，不回传原始消息
            log.error("[ChatBI] 查询失败: question={}", question, e);
            return Result.error("查询失败，请稍后重试");
        }
    }
}
