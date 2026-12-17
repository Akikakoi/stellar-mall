package com.stellar.controller.admin;

import com.stellar.annotation.Idempotent;
import com.stellar.annotation.RequireRole;
import com.stellar.dto.CouponSaveDTO;
import com.stellar.entity.Coupon;
import com.stellar.exception.BaseException;
import com.stellar.result.PageResult;
import com.stellar.result.Result;
import com.stellar.service.CouponService;
import io.swagger.annotations.Api;
import io.swagger.annotations.ApiOperation;
import jakarta.validation.Valid;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.*;

/**
 * 管理端：优惠券管理。
 * 提供优惠券的创建、更新、删除和分页查询功能。
 */
@RestController
@RequestMapping("/admin/coupon")
@RequiredArgsConstructor
@Api(tags = "管理端：优惠券管理")
public class CouponAdminController {

    private final CouponService couponService;

    @Idempotent(keyPrefix = "admin-coupon-create", windowSeconds = 300)
@RequireRole({1, 2})
    @PostMapping
    @ApiOperation("创建优惠券")
    public Result<Long> create(@RequestBody @Valid CouponSaveDTO dto) {
        return Result.success(couponService.create(toEntity(dto, true)));
    }

    @Idempotent(keyPrefix = "admin-coupon-update", windowSeconds = 300)
@RequireRole({1, 2})
    @PutMapping
    @ApiOperation("更新优惠券")
    public Result<String> update(@RequestBody @Valid CouponSaveDTO dto) {
        if (dto.getId() == null) {
            throw new BaseException("优惠券ID不能为空");
        }
        couponService.update(toEntity(dto, false));
        return Result.success();
    }

    private Coupon toEntity(CouponSaveDTO dto, boolean create) {
        Coupon coupon = new Coupon();
        if (!create) {
            coupon.setId(dto.getId());
        }
        coupon.setName(dto.getName());
        coupon.setType(dto.getType());
        coupon.setConditionAmount(dto.getConditionAmount());
        coupon.setDiscountAmount(dto.getDiscountAmount());
        coupon.setTotalCount(dto.getTotalCount());
        coupon.setPerUserLimit(dto.getPerUserLimit());
        coupon.setStartTime(dto.getStartTime());
        coupon.setEndTime(dto.getEndTime());
        if (dto.getStatus() != null) {
            coupon.setStatus(dto.getStatus());
        } else if (create) {
            coupon.setStatus(1);
        }
        return coupon;
    }

@RequireRole({1, 2})
    @DeleteMapping("/{id}")
    @ApiOperation("删除优惠券")
    public Result<String> delete(@PathVariable Long id) {
        couponService.delete(id);
        return Result.success();
    }

@RequireRole({1, 2})
    @GetMapping("/page")
    @ApiOperation("优惠券分页")
    public Result<PageResult> page(@RequestParam(required = false) String name,
                                   @RequestParam(required = false) Integer status,
                                   @RequestParam(defaultValue = "1") Integer page,
                                   @RequestParam(defaultValue = "10") Integer pageSize) {
        return Result.success(couponService.pageCoupon(name, status, page, pageSize));
    }
}