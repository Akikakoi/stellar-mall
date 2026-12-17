package com.stellar.validation;

import com.stellar.controller.admin.AdminOrderController;
import com.stellar.controller.admin.HomeModuleController;
import com.stellar.controller.user.FavoriteController;
import com.stellar.controller.user.OrderController;
import com.stellar.controller.user.ReviewCommentController;
import com.stellar.controller.admin.ReviewAdminController;
import com.stellar.dto.AfterSaleAuditDTO;
import com.stellar.dto.AfterSaleReturnDTO;
import com.stellar.dto.AfterSaleSubmitDTO;
import com.stellar.dto.CartAddDTO;
import com.stellar.dto.CartUpdateDTO;
import com.stellar.dto.CouponSaveDTO;
import com.stellar.dto.EmployeeCreateDTO;
import com.stellar.dto.EmployeeLoginDTO;
import com.stellar.dto.EmployeeUpdateDTO;
import com.stellar.dto.HomeModuleSaveDTO;
import com.stellar.dto.MallUserLoginDTO;
import com.stellar.dto.MallUserProfileUpdateDTO;
import com.stellar.dto.OrderSubmitDTO;
import com.stellar.dto.PointsAdjustDTO;
import com.stellar.dto.PointsProductSaveDTO;
import com.stellar.dto.PointsRuleSaveDTO;
import com.stellar.dto.ReviewSubmitDTO;
import com.stellar.dto.ServiceItemSaveDTO;
import com.stellar.dto.SiteBgDTO;
import com.stellar.dto.SiteOrbitDTO;
import com.stellar.dto.StockUpdateDTO;
import com.stellar.dto.WalletRechargeDTO;
import com.stellar.entity.PointsRule;
import jakarta.validation.ConstraintViolation;
import jakarta.validation.Validation;
import jakarta.validation.Validator;
import jakarta.validation.ValidatorFactory;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;

import java.math.BigDecimal;
import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Set;

import static org.junit.jupiter.api.Assertions.*;

/**
 * 写接口请求 DTO 的 Bean Validation 规则测试：覆盖前端实际提交的合法 payload 与越界/缺失参数。
 */
class WriteRequestDtoValidationTest {

    private static ValidatorFactory factory;
    private static Validator validator;

    @BeforeAll
    static void init() {
        factory = Validation.buildDefaultValidatorFactory();
        validator = factory.getValidator();
    }

    @AfterAll
    static void close() {
        factory.close();
    }

    private <T> Set<ConstraintViolation<T>> validate(T dto) {
        return validator.validate(dto);
    }

    private void assertValid(Object dto) {
        Set<ConstraintViolation<Object>> violations = validate(dto);
        assertTrue(violations.isEmpty(), () -> "期望校验通过，实际违规："
                + violations.stream().map(v -> v.getPropertyPath() + " " + v.getMessage()).toList());
    }

    private void assertInvalid(Object dto, String... fieldHints) {
        Set<ConstraintViolation<Object>> violations = validate(dto);
        assertFalse(violations.isEmpty(), "期望校验失败，但没有任何违规");
        for (String hint : fieldHints) {
            assertTrue(violations.stream().anyMatch(v -> v.getPropertyPath().toString().contains(hint)),
                    "期望命中字段 " + hint + "，实际违规："
                            + violations.stream().map(v -> v.getPropertyPath() + " " + v.getMessage()).toList());
        }
    }

    // ==================== 购物车 ====================

    @Test
    void cartAdd_validFrontendPayload_passes() {
        CartAddDTO dto = new CartAddDTO();
        dto.setSkuId(1L);
        dto.setQty(2);
        dto.setExtraAmount(new BigDecimal("99.00"));
        dto.setServiceInfo("[{\"id\":\"screen_insurance\",\"title\":\"碎屏险 · 1年\",\"price\":99}]");
        assertValid(dto);

        CartAddDTO qtyOmitted = new CartAddDTO();
        qtyOmitted.setSkuId(1L);
        assertValid(qtyOmitted);
    }

    @Test
    void cartAdd_invalidFields_fail() {
        CartAddDTO dto = new CartAddDTO();
        dto.setSkuId(null);
        dto.setQty(0);
        dto.setExtraAmount(new BigDecimal("-1"));
        dto.setServiceInfo("x".repeat(1001));
        assertInvalid(dto, "skuId", "qty", "extraAmount", "serviceInfo");
    }

    @Test
    void cartUpdate_validAndInvalid() {
        CartUpdateDTO valid = new CartUpdateDTO();
        valid.setId(1L);
        valid.setQty(3);
        valid.setChecked(1);
        assertValid(valid);

        CartUpdateDTO invalid = new CartUpdateDTO();
        invalid.setId(null);
        invalid.setQty(10000);
        invalid.setChecked(2);
        assertInvalid(invalid, "id", "qty", "checked");
    }

    // ==================== 钱包 ====================

    @Test
    void walletRecharge_validAndInvalid() {
        WalletRechargeDTO valid = WalletRechargeDTO.builder()
                .amount(new BigDecimal("100.00")).channel("WECHAT").build();
        assertValid(valid);

        WalletRechargeDTO lowercase = WalletRechargeDTO.builder()
                .amount(new BigDecimal("0.01")).channel("alipay").build();
        assertValid(lowercase);

        WalletRechargeDTO invalid = WalletRechargeDTO.builder()
                .amount(new BigDecimal("0.001")).channel("UNIONPAY").build();
        assertInvalid(invalid, "amount", "channel");

        WalletRechargeDTO missing = WalletRechargeDTO.builder().build();
        assertInvalid(missing, "amount");
    }

    // ==================== 售后 ====================

    @Test
    void afterSaleSubmit_validAndInvalid() {
        AfterSaleSubmitDTO valid = AfterSaleSubmitDTO.builder()
                .orderId(1L).skuId(2L).type(2).reason("质量问题").detail("屏幕有划痕").images(null).build();
        assertValid(valid);

        AfterSaleSubmitDTO invalid = AfterSaleSubmitDTO.builder()
                .type(4).reason("x".repeat(256)).detail("y".repeat(1001)).images("z".repeat(2001)).build();
        assertInvalid(invalid, "orderId", "skuId", "type", "reason", "detail", "images");
    }

    @Test
    void afterSaleAuditAndReturn_validAndInvalid() {
        AfterSaleAuditDTO audit = AfterSaleAuditDTO.builder().id(1L).approved(true).remark("同意").build();
        assertValid(audit);
        AfterSaleAuditDTO badAudit = AfterSaleAuditDTO.builder().remark("x".repeat(256)).build();
        assertInvalid(badAudit, "id", "approved", "remark");

        AfterSaleReturnDTO ret = AfterSaleReturnDTO.builder().id(1L).returnTracking("SF1234567890").build();
        assertValid(ret);
        AfterSaleReturnDTO badRet = AfterSaleReturnDTO.builder().returnTracking("   ").build();
        assertInvalid(badRet, "id", "returnTracking");
    }

    // ==================== 登录 / 员工 / 用户资料 ====================

    @Test
    void mallUserLoginAndProfile_validAndInvalid() {
        MallUserLoginDTO login = new MallUserLoginDTO();
        login.setEmail("user@example.com");
        login.setPassword("secret123");
        assertValid(login);

        MallUserLoginDTO badLogin = new MallUserLoginDTO();
        badLogin.setEmail("not-an-email");
        badLogin.setPassword("   ");
        assertInvalid(badLogin, "email", "password");

        MallUserProfileUpdateDTO profile = new MallUserProfileUpdateDTO();
        profile.setNickname("星耀用户");
        profile.setAvatar("https://cdn.example.com/a.png");
        assertValid(profile);

        MallUserProfileUpdateDTO badProfile = new MallUserProfileUpdateDTO();
        badProfile.setNickname("n".repeat(65));
        badProfile.setAvatar("a".repeat(256));
        assertInvalid(badProfile, "nickname", "avatar");
        assertValid(new MallUserProfileUpdateDTO());
    }

    @Test
    void employeeLoginCreateUpdate_validAndInvalid() {
        EmployeeLoginDTO login = new EmployeeLoginDTO();
        login.setUsername("admin");
        login.setPassword("123456");
        assertValid(login);

        EmployeeCreateDTO create = new EmployeeCreateDTO();
        create.setUsername("operator");
        create.setPassword("123456");
        create.setName("运营");
        create.setPhone("13800138000");
        create.setSex(1);
        create.setIdNumber("110101199001011234");
        create.setStatus(1);
        assertValid(create);

        EmployeeCreateDTO badCreate = new EmployeeCreateDTO();
        badCreate.setUsername("u".repeat(33));
        badCreate.setPassword("12345");
        badCreate.setName("");
        badCreate.setPhone("138001380001");
        badCreate.setSex(3);
        badCreate.setStatus(2);
        badCreate.setRole(5);
        assertInvalid(badCreate, "username", "password", "name", "phone", "sex", "status", "role");

        EmployeeUpdateDTO update = new EmployeeUpdateDTO();
        update.setId(1L);
        update.setName("张三");
        update.setPassword("");
        update.setPhone("");
        update.setSex(0);
        update.setStatus(1);
        assertValid(update);

        EmployeeUpdateDTO badUpdate = new EmployeeUpdateDTO();
        badUpdate.setPassword("123");
        assertInvalid(badUpdate, "id", "password");
    }

    // ==================== 订单 ====================

    @Test
    void orderSubmit_validFrontendPayloadAndNestedInvalid() {
        OrderSubmitDTO.OrderItemDTO item = new OrderSubmitDTO.OrderItemDTO();
        item.setSkuId(10L);
        item.setQuantity(2);
        item.setPrice(new BigDecimal("5999.00"));
        item.setExtraAmount(new BigDecimal("99.00"));
        item.setServiceInfo("[{\"id\":\"screen_insurance\",\"title\":\"碎屏险\",\"price\":99}]");
        OrderSubmitDTO dto = new OrderSubmitDTO();
        dto.setAddress("上海市浦东新区XX路XX号");
        dto.setConsignee("张三");
        dto.setPhone("13800138000");
        dto.setPayMethod(1);
        dto.setRemark("尽快发货");
        dto.setDiscountAmount(new BigDecimal("0"));
        dto.setItems(List.of(item));
        dto.setUsePoints(true);
        dto.setPointsAmount(new BigDecimal("1.00"));
        assertValid(dto);

        OrderSubmitDTO bad = new OrderSubmitDTO();
        bad.setAddress("   ");
        bad.setPayMethod(9);
        OrderSubmitDTO.OrderItemDTO badItem = new OrderSubmitDTO.OrderItemDTO();
        badItem.setSkuId(null);
        badItem.setQuantity(0);
        badItem.setPrice(new BigDecimal("-1"));
        badItem.setServiceInfo("s".repeat(1001));
        bad.setItems(List.of(badItem));
        assertInvalid(bad, "address", "payMethod", "items");
        assertTrue(validate(bad).stream().anyMatch(v -> v.getPropertyPath().toString().contains("items[0].quantity")));
    }

    @Test
    void payAndShipRequestDtos() {
        OrderController.PayRequest pay = new OrderController.PayRequest();
        pay.setPayMethod(4);
        assertValid(pay);
        assertValid(new OrderController.PayRequest());
        OrderController.PayRequest badPay = new OrderController.PayRequest();
        badPay.setPayMethod(5);
        assertInvalid(badPay, "payMethod");

        AdminOrderController.ShipRequest ship = new AdminOrderController.ShipRequest();
        ship.setTrackingNo("SF".repeat(32));
        ship.setDeliveryCompany("顺丰速运");
        assertValid(ship);
        AdminOrderController.ShipRequest badShip = new AdminOrderController.ShipRequest();
        badShip.setTrackingNo("T".repeat(65));
        badShip.setDeliveryCompany("C".repeat(33));
        assertInvalid(badShip, "trackingNo", "deliveryCompany");
    }

    // ==================== 站点配置 / 首页模块 ====================

    @Test
    void siteConfig_validAndInvalid() {
        SiteBgDTO bg = new SiteBgDTO();
        bg.setBgImage("https://cdn.example.com/bg.webp");
        assertValid(bg);
        SiteBgDTO badBg = new SiteBgDTO();
        badBg.setBgImage("x".repeat(2049));
        assertInvalid(badBg, "bgImage");

        SiteOrbitDTO orbit = new SiteOrbitDTO();
        orbit.setSpuIds(List.of(1L, 2L, 3L));
        assertValid(orbit);
        SiteOrbitDTO nullOrbit = new SiteOrbitDTO();
        assertValid(nullOrbit);

        SiteOrbitDTO tooMany = new SiteOrbitDTO();
        List<Long> ids = new ArrayList<>();
        for (long i = 1; i <= 21; i++) {
            ids.add(i);
        }
        tooMany.setSpuIds(ids);
        assertInvalid(tooMany, "spuIds");

        SiteOrbitDTO badElement = new SiteOrbitDTO();
        badElement.setSpuIds(java.util.Arrays.asList(1L, 0L, null));
        assertInvalid(badElement, "spuIds");
    }

    @Test
    void homeModuleSaveAndBatchSort_validAndInvalid() {
        HomeModuleSaveDTO dto = new HomeModuleSaveDTO();
        dto.setType("PRODUCT_GRID");
        dto.setTitle("精选好物");
        dto.setConfig("{\"spuIds\":[1,2,3]}");
        dto.setSortOrder(0);
        dto.setStatus(1);
        assertValid(dto);

        HomeModuleSaveDTO bad = new HomeModuleSaveDTO();
        bad.setType("t".repeat(33));
        bad.setTitle("标题".repeat(51));
        bad.setSortOrder(-1);
        bad.setStatus(2);
        assertInvalid(bad, "type", "title", "sortOrder", "status");

        HomeModuleController.BatchSortItem item1 = new HomeModuleController.BatchSortItem();
        item1.setId(1L);
        item1.setSortOrder(0);
        HomeModuleController.BatchSortItem item2 = new HomeModuleController.BatchSortItem();
        item2.setId(2L);
        item2.setSortOrder(1);
        HomeModuleController.BatchSortRequest request = new HomeModuleController.BatchSortRequest();
        request.setItems(List.of(item1, item2));
        assertValid(request);
        assertValid(new HomeModuleController.BatchSortRequest());

        HomeModuleController.BatchSortItem badItem = new HomeModuleController.BatchSortItem();
        badItem.setId(null);
        badItem.setSortOrder(-1);
        HomeModuleController.BatchSortRequest badRequest = new HomeModuleController.BatchSortRequest();
        badRequest.setItems(List.of(badItem));
        assertInvalid(badRequest, "items[0].id", "items[0].sortOrder");

        HomeModuleController.BatchSortRequest huge = new HomeModuleController.BatchSortRequest();
        huge.setItems(new ArrayList<>(Collections.nCopies(201, item1)));
        assertInvalid(huge, "items");
    }

    // ==================== 积分 ====================

    @Test
    void pointsAdjustAndProductAndRule_validAndInvalid() {
        PointsAdjustDTO adjust = PointsAdjustDTO.builder()
                .userId(1L).points(100).description("活动补发").build();
        assertValid(adjust);
        PointsAdjustDTO badAdjust = PointsAdjustDTO.builder()
                .userId(1L).points(100000).description("d".repeat(151)).build();
        assertInvalid(badAdjust, "points", "description");

        PointsProductSaveDTO product = PointsProductSaveDTO.builder()
                .name("5元满减券").productType("COUPON").pointsPrice(100)
                .stock(10).imageUrl("").description("").couponId(1L).status(1).sortOrder(0).build();
        assertValid(product);
        PointsProductSaveDTO badProduct = PointsProductSaveDTO.builder()
                .name("n".repeat(201)).productType("t".repeat(51)).pointsPrice(0)
                .stock(-1).imageUrl("i".repeat(501)).description("d".repeat(1001))
                .couponId(0L).status(2).sortOrder(1000).build();
        assertInvalid(badProduct, "name", "productType", "pointsPrice", "stock",
                "imageUrl", "description", "couponId", "status", "sortOrder");

        PointsRuleSaveDTO rule = PointsRuleSaveDTO.builder()
                .ruleType("ORDER").ruleName("下单赚积分").earnPoints(5)
                .conditionValue(new BigDecimal("1.00")).maxPerDay(100).maxPerOrder(500)
                .status(1).description("每消费1元得5积分").build();
        assertValid(rule);

        PointsRule badRule = rule.toEntity();
        assertNotNull(badRule);

        PointsRuleSaveDTO badRuleDto = PointsRuleSaveDTO.builder()
                .ruleType("UNKNOWN").ruleName("r".repeat(101)).earnPoints(0)
                .conditionValue(new BigDecimal("-1")).maxPerDay(0).maxPerOrder(10000)
                .status(2).description("d".repeat(501)).build();
        assertInvalid(badRuleDto, "ruleType", "ruleName", "earnPoints", "conditionValue",
                "maxPerDay", "maxPerOrder", "status", "description");

        assertEquals(1, rule.toEntity().getStatus(), "新增规则未传 status 时默认启用");
        PointsRuleSaveDTO updateNoStatus = PointsRuleSaveDTO.builder()
                .id(9L).ruleType("ORDER").ruleName("下单赚积分").earnPoints(5).build();
        assertNull(updateNoStatus.toEntity().getStatus(), "更新规则未传 status 时不应覆盖旧值");
    }

    // ==================== 评价 / 回复 ====================

    @Test
    void reviewSubmit_validAndInvalid() {
        ReviewSubmitDTO valid = ReviewSubmitDTO.builder()
                .spuId(1L).skuId(2L).orderId(3L).orderNo("ORD202612170001")
                .rating(5).content("手机很好用，物流很快").build();
        assertValid(valid);

        ReviewSubmitDTO bad = ReviewSubmitDTO.builder()
                .rating(6).content("   ").orderNo("o".repeat(51)).pics("p".repeat(1001)).build();
        assertInvalid(bad, "spuId", "rating", "content", "orderNo", "pics");
    }

    @Test
    void replyAndCommentRequestDtos() {
        ReviewAdminController.ReplyRequest reply = new ReviewAdminController.ReplyRequest();
        reply.setReply("感谢支持");
        assertValid(reply);
        ReviewAdminController.ReplyRequest emptyReply = new ReviewAdminController.ReplyRequest();
        emptyReply.setReply("");
        assertValid(emptyReply);
        ReviewAdminController.ReplyRequest badReply = new ReviewAdminController.ReplyRequest();
        badReply.setReply("r".repeat(501));
        assertInvalid(badReply, "reply");
        assertInvalid(new ReviewAdminController.ReplyRequest(), "reply");

        ReviewCommentController.CommentRequest comment = new ReviewCommentController.CommentRequest();
        comment.setContent("同感");
        assertValid(comment);
        ReviewCommentController.CommentRequest badComment = new ReviewCommentController.CommentRequest();
        badComment.setContent("   ");
        assertInvalid(badComment, "content");
        ReviewCommentController.CommentRequest longComment = new ReviewCommentController.CommentRequest();
        longComment.setContent("c".repeat(501));
        assertInvalid(longComment, "content");
    }

    @Test
    void favoriteBatchCheck_validAndInvalid() {
        FavoriteController.BatchCheckRequest valid = new FavoriteController.BatchCheckRequest();
        valid.setSpuIds(List.of(1L, 2L));
        assertValid(valid);
        assertValid(new FavoriteController.BatchCheckRequest());

        FavoriteController.BatchCheckRequest bad = new FavoriteController.BatchCheckRequest();
        bad.setSpuIds(java.util.Arrays.asList(1L, 0L, null));
        assertInvalid(bad, "spuIds");

        FavoriteController.BatchCheckRequest huge = new FavoriteController.BatchCheckRequest();
        List<Long> ids = new ArrayList<>();
        for (long i = 1; i <= 501; i++) {
            ids.add(i);
        }
        huge.setSpuIds(ids);
        assertInvalid(huge, "spuIds");
    }

    // ==================== 优惠券 / 保障服务 / 库存 ====================

    @Test
    void couponSave_validAndInvalid() {
        CouponSaveDTO valid = CouponSaveDTO.builder()
                .name("双12满100减10").type(1)
                .conditionAmount(new BigDecimal("100.00")).discountAmount(new BigDecimal("10.00"))
                .totalCount(1000).perUserLimit(2)
                .startTime(LocalDateTime.of(2026, 12, 17, 0, 0))
                .endTime(LocalDateTime.of(2026, 12, 25, 23, 59, 59))
                .status(1).build();
        assertValid(valid);

        CouponSaveDTO validDiscount = CouponSaveDTO.builder()
                .name("85折券").type(2)
                .conditionAmount(new BigDecimal("0")).discountAmount(new BigDecimal("0.85"))
                .totalCount(100).perUserLimit(1)
                .startTime(LocalDateTime.of(2026, 12, 17, 0, 0))
                .endTime(LocalDateTime.of(2026, 12, 18, 0, 0)).build();
        assertValid(validDiscount);

        CouponSaveDTO badRange = CouponSaveDTO.builder()
                .name("时间倒置").type(1)
                .conditionAmount(new BigDecimal("10")).discountAmount(new BigDecimal("1"))
                .totalCount(10).perUserLimit(1)
                .startTime(LocalDateTime.of(2026, 12, 18, 0, 0))
                .endTime(LocalDateTime.of(2026, 12, 17, 0, 0)).build();
        assertInvalid(badRange, "timeRangeValid");

        CouponSaveDTO badRatio = CouponSaveDTO.builder()
                .name("非法折扣").type(2)
                .conditionAmount(new BigDecimal("0")).discountAmount(new BigDecimal("1.20"))
                .totalCount(10).perUserLimit(1)
                .startTime(LocalDateTime.of(2026, 12, 17, 0, 0))
                .endTime(LocalDateTime.of(2026, 12, 18, 0, 0)).build();
        assertInvalid(badRatio, "discountRatioValid");

        CouponSaveDTO missing = new CouponSaveDTO();
        assertInvalid(missing, "name", "type", "conditionAmount", "discountAmount",
                "totalCount", "perUserLimit", "startTime", "endTime");
    }

    @Test
    void serviceItemSave_validAndInvalid() {
        ServiceItemSaveDTO valid = ServiceItemSaveDTO.builder()
                .code("screen_insurance").title("碎屏险 · 1年")
                .price(new BigDecimal("99.00")).description("官方碎屏保障").status(1).build();
        assertValid(valid);

        ServiceItemSaveDTO updateNoCode = ServiceItemSaveDTO.builder()
                .id(1L).title("碎屏险 · 2年").price(new BigDecimal("169.00")).build();
        assertValid(updateNoCode);

        ServiceItemSaveDTO bad = ServiceItemSaveDTO.builder()
                .code("Bad-Code").title("  ").price(new BigDecimal("-0.01"))
                .description("d".repeat(256)).status(2).build();
        assertInvalid(bad, "code", "title", "price", "description", "status");
    }

    @Test
    void stockUpdate_validAndInvalid() {
        StockUpdateDTO valid = StockUpdateDTO.builder()
                .skuId(1L).delta(-10).warnStock(5).remark("盘点").build();
        assertValid(valid);

        StockUpdateDTO bad = StockUpdateDTO.builder()
                .delta(-1000001).warnStock(-1).remark("r".repeat(256)).build();
        assertInvalid(bad, "skuId", "delta", "warnStock", "remark");
    }
}
