package com.stellar.validation;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.stellar.config.GlobalExceptionHandler;
import com.stellar.context.BaseContext;
import com.stellar.controller.admin.AdminOrderController;
import com.stellar.controller.admin.CouponAdminController;
import com.stellar.controller.admin.EmployeeController;
import com.stellar.controller.admin.HomeModuleController;
import com.stellar.controller.admin.InventoryController;
import com.stellar.controller.admin.ReviewAdminController;
import com.stellar.controller.user.CartController;
import com.stellar.controller.user.FavoriteController;
import com.stellar.controller.user.OrderController;
import com.stellar.controller.user.ReviewCommentController;
import com.stellar.controller.user.ReviewController;
import com.stellar.dto.CartAddDTO;
import com.stellar.dto.CouponSaveDTO;
import com.stellar.dto.HomeModuleSaveDTO;
import com.stellar.entity.Coupon;
import com.stellar.entity.Review;
import com.stellar.json.JacksonObjectMapper;
import com.stellar.service.CartService;
import com.stellar.service.CouponService;
import com.stellar.service.EmployeeService;
import com.stellar.service.FavoriteService;
import com.stellar.service.HomeModuleService;
import com.stellar.service.InventoryService;
import com.stellar.service.LoginAttemptService;
import com.stellar.service.OrderService;
import com.stellar.service.ReviewCommentService;
import com.stellar.service.ReviewService;
import com.stellar.service.TokenBlacklistService;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.http.MediaType;
import org.springframework.http.converter.HttpMessageConverter;
import org.springframework.http.converter.json.MappingJackson2HttpMessageConverter;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.validation.beanvalidation.LocalValidatorFactoryBean;

import java.math.BigDecimal;
import java.time.LocalDateTime;
import java.util.List;

import static org.hamcrest.Matchers.containsString;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyList;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.ArgumentMatchers.isNull;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.put;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/**
 * 通过独立 MockMvc 验证：控制器 @Valid + GlobalExceptionHandler 的 400 行为、map 入参 DTO 化、
 * 原始实体入参替换后的字段白名单映射，以及可选请求体（登出/发货无 body）不被误伤。
 */
class ControllerValidationMvcTest {

    private static LocalValidatorFactoryBean validator;

    @BeforeAll
    static void initValidator() {
        validator = new LocalValidatorFactoryBean();
        validator.afterPropertiesSet();
    }

    @AfterAll
    static void closeValidator() {
        validator.close();
    }

    @BeforeEach
    void clearContext() {
        BaseContext.remove();
    }

    @AfterEach
    void cleanContext() {
        BaseContext.remove();
    }

    private MockMvc mvc(Object... controllers) {
        ObjectMapper objectMapper = new JacksonObjectMapper();
        HttpMessageConverter<?> converter = new MappingJackson2HttpMessageConverter(objectMapper);
        return MockMvcBuilders.standaloneSetup(controllers)
                .setControllerAdvice(new GlobalExceptionHandler())
                .setValidator(validator)
                .setMessageConverters(converter)
                .build();
    }

    @Test
    void cartAdd_invalidQtyReturns400AndSkipsService() throws Exception {
        CartService cartService = mock(CartService.class);
        MockMvc mvc = mvc(new CartController(cartService));

        mvc.perform(post("/user/cart")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"skuId\":1,\"qty\":0}"))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.code").value(400))
                .andExpect(jsonPath("$.msg", containsString("数量不能小于1")));
        verifyNoInteractions(cartService);

        mvc.perform(post("/user/cart")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"skuId\":1,\"qty\":2,\"extraAmount\":99.00}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(1));
        ArgumentCaptor<CartAddDTO> captor = ArgumentCaptor.forClass(CartAddDTO.class);
        verify(cartService).add(isNull(), captor.capture());
        assertEquals(1L, captor.getValue().getSkuId());
        assertEquals(2, captor.getValue().getQty());
    }

    @Test
    void employeeLoginAndRefresh_validateRequiredFields_logoutStaysOptional() throws Exception {
        EmployeeService employeeService = mock(EmployeeService.class);
        LoginAttemptService loginAttemptService = mock(LoginAttemptService.class);
        TokenBlacklistService tokenBlacklistService = mock(TokenBlacklistService.class);
        EmployeeController controller = new EmployeeController(employeeService, loginAttemptService, tokenBlacklistService);
        MockMvc mvc = mvc(controller);

        mvc.perform(post("/admin/employee/login")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"username\":\"\",\"password\":\"123456\"}"))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.msg", containsString("用户名不能为空")));

        mvc.perform(post("/admin/employee/refresh")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{}"))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.msg", containsString("refreshToken不能为空")));
        verify(employeeService, never()).login(any());
        verify(employeeService, never()).refresh(any());

        mvc.perform(post("/admin/employee/logout"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(1));
        verify(employeeService).logout(isNull());
    }

    @Test
    void couponCreate_validatesTimeRange_andMapsWhitelistedFields() throws Exception {
        CouponService couponService = mock(CouponService.class);
        when(couponService.create(any(Coupon.class))).thenReturn(10L);
        MockMvc mvc = mvc(new CouponAdminController(couponService));

        String badTime = "{\"name\":\"双12满减\",\"type\":1,\"conditionAmount\":100,\"discountAmount\":10,"
                + "\"totalCount\":100,\"perUserLimit\":1,"
                + "\"startTime\":\"2026-12-18 00:00:00\",\"endTime\":\"2026-12-17 00:00:00\"}";
        mvc.perform(post("/admin/coupon")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(badTime))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.msg", containsString("结束时间必须晚于开始时间")));
        verifyNoInteractions(couponService);

        String valid = "{\"name\":\"双12满100减10\",\"type\":1,\"conditionAmount\":100,\"discountAmount\":10,"
                + "\"totalCount\":1000,\"perUserLimit\":2,"
                + "\"startTime\":\"2026-12-17 00:00:00\",\"endTime\":\"2026-12-25 23:59:59\","
                + "\"status\":1,\"receivedCount\":999,\"createUser\":888}";
        mvc.perform(post("/admin/coupon")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(valid))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(1))
                .andExpect(jsonPath("$.data").value(10));

        ArgumentCaptor<Coupon> captor = ArgumentCaptor.forClass(Coupon.class);
        verify(couponService).create(captor.capture());
        Coupon saved = captor.getValue();
        assertEquals("双12满100减10", saved.getName());
        assertEquals(1, saved.getStatus());
        assertNull(saved.getReceivedCount(), "客户端不能注入 receivedCount");
        assertNull(saved.getUsedCount(), "客户端不能注入 usedCount");
        assertNull(saved.getCreateUser(), "客户端不能注入 createUser");

        String updateWithoutId = "{\"name\":\"无ID更新\",\"type\":1,\"conditionAmount\":100,\"discountAmount\":10,"
                + "\"totalCount\":1000,\"perUserLimit\":2,"
                + "\"startTime\":\"2026-12-17 00:00:00\",\"endTime\":\"2026-12-25 23:59:59\"}";
        mvc.perform(put("/admin/coupon")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(updateWithoutId))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(0))
                .andExpect(jsonPath("$.msg").value("优惠券ID不能为空"));
        verify(couponService, never()).update(any(Coupon.class));
    }

    @Test
    void reviewSubmit_ignoresMassAssignmentFields() throws Exception {
        ReviewService reviewService = mock(ReviewService.class);
        when(reviewService.submit(any(Review.class))).thenReturn(99L);
        MockMvc mvc = mvc(new ReviewController(reviewService));

        String body = "{\"spuId\":5,\"skuId\":6,\"orderId\":7,\"orderNo\":\"ORD202612170001\","
                + "\"rating\":5,\"content\":\"很好用，物流很快\","
                + "\"userId\":999,\"status\":0,\"reply\":\"hack\",\"id\":123}";
        mvc.perform(post("/user/review")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(body))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(1))
                .andExpect(jsonPath("$.data").value(99));

        ArgumentCaptor<Review> captor = ArgumentCaptor.forClass(Review.class);
        verify(reviewService).submit(captor.capture());
        Review saved = captor.getValue();
        assertEquals(5L, saved.getSpuId());
        assertEquals(6L, saved.getSkuId());
        assertEquals(7L, saved.getOrderId());
        assertEquals("ORD202612170001", saved.getOrderNo());
        assertEquals(5, saved.getRating());
        assertEquals("很好用，物流很快", saved.getContent());
        assertNull(saved.getUserId(), "userId 只能由服务端从登录态写入");
        assertNull(saved.getStatus(), "status 只能由服务端写入");
        assertNull(saved.getReply(), "reply 只能由管理端写入");
        assertNull(saved.getId(), "id 只能由数据库生成");
    }

    @Test
    void orderPay_malformedAndOutOfRangePayMethodReturn400Not500() throws Exception {
        OrderService orderService = mock(OrderService.class);
        MockMvc mvc = mvc(new OrderController(orderService));

        mvc.perform(post("/user/order/1/pay")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"payMethod\":\"abc\"}"))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.code").value(400))
                .andExpect(jsonPath("$.msg").value("请求体 JSON 格式错误"));

        mvc.perform(post("/user/order/1/pay")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"payMethod\":9}"))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.msg", containsString("支付方式不正确")));
        verifyNoInteractions(orderService);

        mvc.perform(post("/user/order/1/pay")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"payMethod\":4}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(1));
        verify(orderService).pay(eq(1L), any(), eq(4));
    }

    @Test
    void adminShip_rejectsOverlongTrackingNo_andAllowsMissingBody() throws Exception {
        OrderService orderService = mock(OrderService.class);
        MockMvc mvc = mvc(new AdminOrderController(orderService));

        String tooLong = "{\"trackingNo\":\"" + "T".repeat(65) + "\",\"deliveryCompany\":\"顺丰速运\"}";
        mvc.perform(post("/admin/order/5/ship")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(tooLong))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.msg", containsString("物流单号长度不能超过64个字符")));
        verifyNoInteractions(orderService);

        mvc.perform(post("/admin/order/5/ship"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(1));
        verify(orderService).ship(5L, null, null);
    }

    @Test
    void reviewReply_requiresReplyField_butAllowsClearingWithEmptyString() throws Exception {
        ReviewService reviewService = mock(ReviewService.class);
        MockMvc mvc = mvc(new ReviewAdminController(reviewService));

        mvc.perform(post("/admin/review/3/reply")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{}"))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.msg", containsString("回复内容不能为空")));
        verifyNoInteractions(reviewService);

        mvc.perform(post("/admin/review/3/reply")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"reply\":\"\"}"))
                .andExpect(status().isOk());
        verify(reviewService).reply(3L, "");
    }

    @Test
    void reviewComment_rejectsBlankContent() throws Exception {
        ReviewCommentService commentService = mock(ReviewCommentService.class);
        MockMvc mvc = mvc(new ReviewCommentController(commentService));

        mvc.perform(post("/user/review/3/comment")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"content\":\"   \"}"))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.msg", containsString("评论内容不能为空")));
        verifyNoInteractions(commentService);

        mvc.perform(post("/user/review/3/comment")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"content\":\"同感\"}"))
                .andExpect(status().isOk());
        verify(commentService).comment(3L, "同感");
    }

    @Test
    void favoriteBatchCheck_capsBatchSize_andValidatesIds() throws Exception {
        FavoriteService favoriteService = mock(FavoriteService.class);
        MockMvc mvc = mvc(new FavoriteController(favoriteService));

        mvc.perform(post("/user/favorite/batch-check")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"spuIds\":[1,0]}"))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.msg", containsString("商品ID必须为正数")));
        verifyNoInteractions(favoriteService);

        StringBuilder sb = new StringBuilder("{\"spuIds\":[");
        for (int i = 1; i <= 501; i++) {
            if (i > 1) {
                sb.append(',');
            }
            sb.append(i);
        }
        sb.append("]}");
        mvc.perform(post("/user/favorite/batch-check")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(sb.toString()))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.msg", containsString("一次最多查询500个商品")));
        verifyNoInteractions(favoriteService);

        mvc.perform(post("/user/favorite/batch-check")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{}"))
                .andExpect(status().isOk());
        verify(favoriteService).listFavoritedSpuIds(isNull(), isNull());
    }

    @Test
    @SuppressWarnings({"unchecked", "rawtypes"})
    void homeModuleBatchSort_validatesNestedItems_andMapsDto() throws Exception {
        HomeModuleService homeModuleService = mock(HomeModuleService.class);
        MockMvc mvc = mvc(new HomeModuleController(homeModuleService));

        mvc.perform(put("/admin/home-module/batch-sort")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"items\":[{\"id\":1,\"sortOrder\":-1}]}"))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.msg", containsString("排序值不能为负数")));
        verifyNoInteractions(homeModuleService);

        mvc.perform(put("/admin/home-module/batch-sort")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"items\":[{\"id\":1,\"sortOrder\":0},{\"id\":2,\"sortOrder\":1}]}"))
                .andExpect(status().isOk());
        ArgumentCaptor<List<HomeModuleSaveDTO>> captor = ArgumentCaptor.forClass((Class) List.class);
        verify(homeModuleService).batchSort(captor.capture());
        List<HomeModuleSaveDTO> items = captor.getValue();
        assertEquals(2, items.size());
        assertEquals(1L, items.get(0).getId());
        assertEquals(0, items.get(0).getSortOrder());
        assertEquals(2L, items.get(1).getId());
        assertEquals(1, items.get(1).getSortOrder());
    }

    @Test
    void inventoryUpdateStock_malformedDeltaReturns400_andValidPayloadCallsService() throws Exception {
        InventoryService inventoryService = mock(InventoryService.class);
        MockMvc mvc = mvc(new InventoryController(inventoryService));

        mvc.perform(put("/admin/inventory/stock")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"skuId\":1,\"delta\":\"abc\"}"))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.msg").value("请求体 JSON 格式错误"));
        verifyNoInteractions(inventoryService);

        mvc.perform(put("/admin/inventory/stock")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"delta\":5}"))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.msg", containsString("不能为空")));
        verifyNoInteractions(inventoryService);

        mvc.perform(put("/admin/inventory/stock")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"skuId\":10,\"delta\":-3,\"warnStock\":5,\"remark\":\"盘点\"}"))
                .andExpect(status().isOk());
        verify(inventoryService).updateStock(10L, -3, 5, "盘点");
    }
}
