package com.stellar.controller.user;

import com.stellar.result.Result;
import com.stellar.service.ReviewCommentService;
import io.swagger.annotations.Api;
import io.swagger.annotations.ApiOperation;
import jakarta.validation.Valid;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;
import lombok.Data;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.*;

@RestController
@RequestMapping("/user/review")
@RequiredArgsConstructor
@Api(tags = "C端：评价评论")
public class ReviewCommentController {

    private final ReviewCommentService commentService;

    @GetMapping("/{reviewId}/comments")
    @ApiOperation("获取某条评价的所有评论")
    public Result<Object> listComments(@PathVariable Long reviewId) {
        return Result.success(commentService.listByReviewId(reviewId));
    }

    @PostMapping("/{reviewId}/comment")
    @ApiOperation("对评价发表评论")
    public Result<String> comment(@PathVariable Long reviewId,
                                  @RequestBody @Valid CommentRequest body) {
        commentService.comment(reviewId, body.getContent());
        return Result.success();
    }

    @Data
    public static class CommentRequest {
        @NotBlank(message = "评论内容不能为空")
        @Size(max = 500, message = "评论内容长度不能超过500个字符")
        private String content;
    }
}
