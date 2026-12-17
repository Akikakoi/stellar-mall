package com.stellar.controller.admin;

import com.stellar.annotation.RequireRole;
import com.stellar.consistency.ConsistencyTaskProcessor;
import com.stellar.result.PageResult;
import com.stellar.result.Result;
import com.stellar.service.ConsistencyTaskService;
import io.swagger.annotations.Api;
import io.swagger.annotations.ApiOperation;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.*;

import java.util.Map;

/**
 * 管理端：最终一致性补偿任务查询与手动重试。
 */
@RestController
@RequestMapping("/admin/consistency-tasks")
@RequiredArgsConstructor
@Api(tags = "管理端：一致性补偿任务")
public class ConsistencyTaskAdminController {

    private final ConsistencyTaskService consistencyTaskService;
    private final ConsistencyTaskProcessor consistencyTaskProcessor;

    @RequireRole({1, 2})
    @GetMapping("/page")
    @ApiOperation("分页查询补偿任务，支持 status/taskType/bizId 过滤")
    public Result<PageResult> page(
            @RequestParam(defaultValue = "1") int page,
            @RequestParam(defaultValue = "10") int pageSize,
            @RequestParam(required = false) Integer status,
            @RequestParam(required = false) String taskType,
            @RequestParam(required = false) String bizId) {
        return Result.success(consistencyTaskService.pageTasks(page, pageSize, status, taskType, bizId));
    }

    @RequireRole({1, 2})
    @GetMapping("/stats")
    @ApiOperation("补偿任务统计：total/pending/processing/success/dead")
    public Result<Map<String, Long>> stats() {
        return Result.success(consistencyTaskService.stats());
    }

    @RequireRole({1, 2})
    @PostMapping("/retry/{id}")
    @ApiOperation("单条手动重试：重置为待处理后立即执行一次")
    public Result<Boolean> retry(@PathVariable Long id) {
        return Result.success(consistencyTaskProcessor.retryTask(id));
    }
}
