package com.stellar.controller.admin;

import com.stellar.annotation.Idempotent;
import com.stellar.annotation.RequireRole;
import com.stellar.dto.HomeModuleSaveDTO;
import com.stellar.entity.HomeModule;
import com.stellar.result.Result;
import com.stellar.service.HomeModuleService;
import io.swagger.annotations.Api;
import io.swagger.annotations.ApiOperation;
import jakarta.validation.Valid;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Size;
import lombok.Data;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.*;

import java.util.ArrayList;
import java.util.List;

@RestController
@RequestMapping("/admin/home-module")
@RequiredArgsConstructor
@Api(tags = "管理端：首页装修模块")
public class HomeModuleController {

    private final HomeModuleService homeModuleService;

    @Idempotent(keyPrefix = "admin-home-module-create", windowSeconds = 300)
@RequireRole({1, 2})
    @PostMapping
    @ApiOperation("新增模块")
    public Result<Long> create(@Valid @RequestBody HomeModuleSaveDTO dto) {
        return Result.success(homeModuleService.create(dto));
    }

@RequireRole({1, 2})
    @PutMapping("/{id}")
    @ApiOperation("更新模块")
    public Result<String> update(@PathVariable Long id, @Valid @RequestBody HomeModuleSaveDTO dto) {
        dto.setId(id);
        homeModuleService.update(dto);
        return Result.success();
    }

@RequireRole({1, 2})
    @DeleteMapping("/{id}")
    @ApiOperation("删除模块")
    public Result<String> delete(@PathVariable Long id) {
        homeModuleService.delete(id);
        return Result.success();
    }

@RequireRole({1, 2})
    @GetMapping("/list")
    @ApiOperation("获取全部模块列表")
    public Result<List<HomeModule>> list() {
        return Result.success(homeModuleService.listAll());
    }

@RequireRole({1, 2})
    @PutMapping("/batch-sort")
    @ApiOperation("批量更新排序")
    public Result<String> batchSort(@RequestBody @Valid BatchSortRequest body) {
        List<BatchSortItem> items = body.getItems();
        if (items != null && !items.isEmpty()) {
            List<HomeModuleSaveDTO> dtos = new ArrayList<>(items.size());
            for (BatchSortItem item : items) {
                HomeModuleSaveDTO dto = new HomeModuleSaveDTO();
                dto.setId(item.getId());
                dto.setSortOrder(item.getSortOrder());
                dtos.add(dto);
            }
            homeModuleService.batchSort(dtos);
        }
        return Result.success();
    }

    @Data
    public static class BatchSortRequest {
        @Size(max = 200, message = "一次最多排序200个模块")
        private List<@NotNull(message = "模块ID不能为空") @Valid BatchSortItem> items;
    }

    @Data
    public static class BatchSortItem {
        @NotNull(message = "模块ID不能为空")
        private Long id;
        @NotNull(message = "排序值不能为空")
        @Min(value = 0, message = "排序值不能为负数")
        @Max(value = 999999, message = "排序值过大")
        private Integer sortOrder;
    }
}
