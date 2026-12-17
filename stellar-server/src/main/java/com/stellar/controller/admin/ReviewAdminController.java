package com.stellar.controller.admin;

import com.stellar.result.PageResult;
import com.stellar.annotation.RequireRole;
import com.stellar.result.Result;
import com.stellar.service.ReviewService;
import io.swagger.annotations.Api;
import io.swagger.annotations.ApiOperation;
import jakarta.validation.Valid;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Size;
import lombok.Data;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.*;

@RestController
@RequestMapping("/admin/review")
@RequiredArgsConstructor
@Api(tags = "管理端：评价管理")
public class ReviewAdminController {

    private final ReviewService reviewService;

@RequireRole({1, 2, 3})
    @GetMapping("/page")
    @ApiOperation("评价分页，支持按 spuId / 商品名称 / status / 是否已回复 / 差评筛选")
    public Result<PageResult> page(@RequestParam(required = false) Long spuId,
                                   @RequestParam(required = false) Integer status,
                                   @RequestParam(required = false) String spuName,
                                   @RequestParam(required = false) Boolean hasReply,
                                   @RequestParam(required = false) Integer maxRating,
                                   @RequestParam(defaultValue = "1") Integer page,
                                   @RequestParam(defaultValue = "10") Integer pageSize) {
        return Result.success(reviewService.pageAll(spuId, status, spuName, hasReply, maxRating, page, pageSize));
    }

@RequireRole({1, 2, 3})
    @PostMapping("/{id}/reply")
    @ApiOperation("回复评价")
    public Result<String> reply(@PathVariable Long id, @RequestBody @Valid ReplyRequest body) {
        reviewService.reply(id, body.getReply());
        return Result.success();
    }

    @Data
    public static class ReplyRequest {
        @NotNull(message = "回复内容不能为空")
        @Size(max = 500, message = "回复内容长度不能超过500个字符")
        private String reply;
    }

@RequireRole({1, 2, 3})
    @PostMapping("/{id}/hide")
    @ApiOperation("隐藏评价")
    public Result<String> hide(@PathVariable Long id) {
        reviewService.hide(id);
        return Result.success();
    }

@RequireRole({1, 2, 3})
    @PostMapping("/{id}/show")
    @ApiOperation("显示评价")
    public Result<String> show(@PathVariable Long id) {
        reviewService.show(id);
        return Result.success();
    }
}