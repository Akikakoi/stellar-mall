package com.stellar.service.impl;

import co.elastic.clients.elasticsearch.ElasticsearchClient;
import co.elastic.clients.elasticsearch.core.SearchRequest;
import co.elastic.clients.elasticsearch.core.SearchResponse;
import co.elastic.clients.elasticsearch.core.search.Hit;
import co.elastic.clients.elasticsearch.core.search.HitsMetadata;
import co.elastic.clients.util.ObjectBuilder;
import com.stellar.elasticsearch.doc.SpuDocument;
import com.stellar.entity.Spu;
import com.stellar.entity.UserBehavior;
import com.stellar.mapper.SpuMapper;
import com.stellar.mapper.UserBehaviorMapper;
import com.stellar.properties.RecommendProperties;
import com.stellar.vo.RecommendItemVO;
import com.stellar.vo.RecommendResultVO;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.ArgumentMatchers;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.data.elasticsearch.core.ElasticsearchOperations;
import org.springframework.data.elasticsearch.core.SearchHit;
import org.springframework.data.elasticsearch.core.SearchHits;
import org.springframework.data.elasticsearch.core.query.Query;

import java.io.IOException;
import java.math.BigDecimal;
import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.function.Function;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

/**
 * 推荐服务单测：冷启动、混合推荐、device 兜底、seed item-to-item、价格过滤、limit 截断、
 * 语义向量召回与门控标签。ES 一律 mock，不发真实请求。
 */
@ExtendWith(MockitoExtension.class)
@DisplayName("混合推荐 RecommendService")
class RecommendServiceImplTest {

    @Mock private UserBehaviorMapper behaviorMapper;
    @Mock private SpuMapper spuMapper;
    @Mock private ObjectProvider<ElasticsearchClient> esClientProvider;
    @Mock private ObjectProvider<ElasticsearchOperations> esOpsProvider;

    private RecommendServiceImpl service;
    private List<Spu> spus;

    @BeforeEach
    void setUp() {
        RecommendProperties props = new RecommendProperties();
        // 既有用例固定走对照组权重：避免断言依赖 userId 的哈希分桶结果
        props.getAb().setEnabled(false);
        // provider 取不到 bean 时（默认 mock 返回 null）服务端走纯离线推荐，不触达真实 ES
        service = new RecommendServiceImpl(behaviorMapper, spuMapper, props, esClientProvider, esOpsProvider);
        spus = List.of(
                spu(1, 1, 100, "商品A", 1, 0),
                spu(2, 1, 120, "商品B", 0, 1),
                spu(3, 1, 150, "商品C", 0, 0),
                spu(4, 2, 200, "商品D", 1, 0),
                spu(5, 2, 250, "商品E", 0, 0),
                spu(6, 3, 50, "商品F", 0, 1)
        );
        when(spuMapper.listAll()).thenReturn(spus);
    }

    private static Spu spu(long id, long cat, double price, String name, int isNew, int isHot) {
        return Spu.builder()
                .id(id).name(name).categoryId(cat).categoryName("分类" + cat)
                .minPrice(BigDecimal.valueOf(price)).maxPrice(BigDecimal.valueOf(price))
                .mainImage("img").status(1).saleCount(10).commentCount(1)
                .isNew(isNew).isHot(isHot).build();
    }

    private static UserBehavior bh(Long userId, String deviceId, long spuId, String type, int daysAgo) {
        return UserBehavior.builder()
                .userId(userId).deviceId(deviceId == null ? "" : deviceId)
                .spuId(spuId).eventType(type)
                .eventTime(LocalDateTime.now().minusDays(daysAgo))
                .build();
    }

    private static Set<Long> ids(RecommendResultVO res) {
        return res.getItems().stream().map(RecommendItemVO::getId).collect(java.util.stream.Collectors.toSet());
    }

    // ===================== ES mock 辅助 =====================

    /** 让模型加载阶段从 ES 读到指定商品的 nameVec。 */
    private void stubItemVectors(Map<Long, double[]> vectors) {
        ElasticsearchOperations esOps = mock(ElasticsearchOperations.class);
        when(esOpsProvider.getIfAvailable()).thenReturn(esOps);
        @SuppressWarnings("unchecked")
        SearchHits<SpuDocument> hits = mock(SearchHits.class);
        List<SearchHit<SpuDocument>> docHits = new ArrayList<>();
        vectors.forEach((id, vec) -> {
            @SuppressWarnings("unchecked")
            SearchHit<SpuDocument> hit = mock(SearchHit.class);
            when(hit.getContent()).thenReturn(SpuDocument.builder().id(id).nameVec(vec).build());
            docHits.add(hit);
        });
        when(hits.iterator()).thenReturn(docHits.iterator());
        when(esOps.search(any(Query.class), eq(SpuDocument.class))).thenReturn(hits);
    }

    /** 让 kNN 调用返回指定命中（score=null 表示 ES 未打分）。 */
    private void stubKnnHits(List<Hit<Void>> hits) throws IOException {
        ElasticsearchClient es = mock(ElasticsearchClient.class);
        when(esClientProvider.getIfAvailable()).thenReturn(es);
        @SuppressWarnings("unchecked")
        SearchResponse<Void> resp = mock(SearchResponse.class);
        @SuppressWarnings("unchecked")
        HitsMetadata<Void> meta = mock(HitsMetadata.class);
        when(resp.hits()).thenReturn(meta);
        when(meta.hits()).thenReturn(hits);
        when(es.search(anySearchFn(), eq(Void.class))).thenReturn(resp);
    }

    private void stubKnnFailure() throws IOException {
        ElasticsearchClient es = mock(ElasticsearchClient.class);
        when(esClientProvider.getIfAvailable()).thenReturn(es);
        when(es.search(anySearchFn(), eq(Void.class))).thenThrow(new IllegalStateException("es down"));
    }

    private static Function<SearchRequest.Builder, ObjectBuilder<SearchRequest>> anySearchFn() {
        return ArgumentMatchers.any();
    }

    private static Hit<Void> knnHit(String id, Double score) {
        @SuppressWarnings("unchecked")
        Hit<Void> hit = mock(Hit.class);
        when(hit.id()).thenReturn(id);
        if (score != null) {
            when(hit.score()).thenReturn(score);
        }
        return hit;
    }

    @Test
    @DisplayName("无行为：热度冷启动，personalized=false")
    void coldStartWithoutBehavior() {
        when(behaviorMapper.listRecentForRecommendation(anyInt())).thenReturn(List.of());

        RecommendResultVO res = service.recommend(null, null, 10, null, null, false);

        assertFalse(res.getPersonalized());
        assertEquals("popular", res.getStrategy());
        assertFalse(res.getItems().isEmpty());
        assertTrue(res.getNote().contains("游客"));
    }

    @Test
    @DisplayName("登录用户有行为：走混合推荐，排除已交互商品")
    void hybridExcludesInteracted() {
        when(behaviorMapper.listRecentForRecommendation(anyInt())).thenReturn(List.of(
                bh(1L, null, 1, "view_item", 1),
                bh(1L, null, 2, "add_to_cart", 2),
                bh(1L, null, 4, "view_item", 3)
        ));

        RecommendResultVO res = service.recommend(1L, null, 10, null, null, false);

        assertTrue(res.getPersonalized());
        assertEquals("hybrid", res.getStrategy());
        Set<Long> got = ids(res);
        assertFalse(got.contains(1L));
        assertFalse(got.contains(2L));
        assertFalse(got.contains(4L));
        assertFalse(res.getItems().isEmpty());
    }

    @Test
    @DisplayName("游客 device_id 有行为：按设备画像个性化")
    void anonymousDeviceUsesHistory() {
        when(behaviorMapper.listRecentForRecommendation(anyInt())).thenReturn(List.of(
                bh(null, "dev-1", 1, "view_item", 1),
                bh(null, "dev-1", 2, "favorite", 2),
                bh(null, "dev-1", 4, "view_item", 3)
        ));

        RecommendResultVO res = service.recommend(null, "dev-1", 10, null, null, false);

        assertTrue(res.getPersonalized());
        assertEquals("hybrid", res.getStrategy());
        assertTrue(res.getNote().contains("设备"));
        Set<Long> got = ids(res);
        assertFalse(got.contains(1L));
        assertFalse(got.contains(2L));
        assertFalse(got.contains(4L));
    }

    @Test
    @DisplayName("maxPrice 过滤：只返回不高于上限的商品")
    void maxPriceFilters() {
        when(behaviorMapper.listRecentForRecommendation(anyInt())).thenReturn(List.of(
                bh(1L, null, 1, "view_item", 1)
        ));

        RecommendResultVO res = service.recommend(1L, null, 10, null, new BigDecimal("100"), false);

        assertFalse(res.getItems().isEmpty());
        for (RecommendItemVO item : res.getItems()) {
            assertTrue(item.getMinPrice().compareTo(new BigDecimal("100")) <= 0,
                    item.getName() + " 超过价格上限");
        }
    }

    @Test
    @DisplayName("seed 商品有 item-to-item 相似度：使用 item 来源与相似理由")
    void seedSimilarityUsed() {
        when(behaviorMapper.listRecentForRecommendation(anyInt())).thenReturn(List.of(
                bh(1L, null, 1, "view_item", 1),
                bh(1L, null, 3, "view_item", 2),
                bh(2L, null, 1, "view_item", 1),
                bh(2L, null, 2, "view_item", 2),
                bh(2L, null, 3, "view_item", 2)
        ));

        RecommendResultVO res = service.recommend(1L, null, 10, 3L, null, false);

        assertEquals("item", res.getStrategy());
        assertTrue(res.getItems().stream().anyMatch(i -> "item".equals(i.getSource())
                && i.getReason().contains("和你在看的")));
        assertFalse(ids(res).contains(3L), "seed 商品本身不应出现在结果里");
    }

    @Test
    @DisplayName("limit 截断：0 至少 1 条，超过上限按 maxLimit 处理")
    void limitClamped() {
        when(behaviorMapper.listRecentForRecommendation(anyInt())).thenReturn(List.of());

        RecommendResultVO zero = service.recommend(null, null, 0, null, null, false);
        assertFalse(zero.getItems().isEmpty());

        RecommendResultVO huge = service.recommend(null, null, 100, null, null, false);
        assertTrue(huge.getItems().size() <= spus.size());
        assertTrue(huge.getItems().size() <= new RecommendProperties().getMaxLimit());
    }

    @Test
    @DisplayName("includeInteracted=true 允许已浏览商品重新出现（凑单场景）")
    void includeInteractedAllowsSeenItems() {
        when(behaviorMapper.listRecentForRecommendation(anyInt())).thenReturn(List.of(
                bh(1L, null, 1, "view_item", 1),
                bh(1L, null, 2, "view_item", 2)
        ));

        RecommendResultVO strict = service.recommend(1L, null, 10, null, null, false);
        RecommendResultVO relaxed = service.recommend(1L, null, 10, null, null, true);

        assertFalse(ids(strict).contains(1L));
        assertTrue(ids(relaxed).contains(1L) || ids(relaxed).contains(2L));
    }

    @Test
    @DisplayName("配置生效：maxPerCategory=1 时每个类目最多 1 条")
    void configurableMaxPerCategory() {
        RecommendProperties custom = new RecommendProperties();
        custom.setMaxPerCategory(1);
        custom.getAb().setEnabled(false);
        RecommendServiceImpl customService = new RecommendServiceImpl(
                behaviorMapper, spuMapper, custom, esClientProvider, esOpsProvider);
        when(behaviorMapper.listRecentForRecommendation(anyInt())).thenReturn(List.of());

        RecommendResultVO res = customService.recommend(null, null, 3, null, null, false);

        assertEquals(3, res.getItems().size(), "3 个类目各 1 条");
        long distinctCategories = res.getItems().stream()
                .map(RecommendItemVO::getCategoryId).distinct().count();
        assertEquals(res.getItems().size(), distinctCategories);
    }

    @Test
    @DisplayName("已下架商品不进入推荐")
    void offShelfExcluded() {
        List<Spu> withOffShelf = new ArrayList<>(spus);
        withOffShelf.add(Spu.builder().id(99L).name("下架商品").categoryId(1L)
                .categoryName("分类1").minPrice(BigDecimal.TEN).maxPrice(BigDecimal.TEN)
                .mainImage("img").status(0).saleCount(999).commentCount(999).build());
        when(spuMapper.listAll()).thenReturn(withOffShelf);
        when(behaviorMapper.listRecentForRecommendation(anyInt())).thenReturn(List.of());

        RecommendResultVO res = service.recommend(null, null, 10, null, null, false);

        assertFalse(ids(res).contains(99L));
    }

    private static UserBehavior search(Long userId, String deviceId, String keyword, int daysAgo) {
        return UserBehavior.builder()
                .userId(userId).deviceId(deviceId == null ? "" : deviceId)
                .eventType("search").keyword(keyword)
                .eventTime(LocalDateTime.now().minusDays(daysAgo))
                .build();
    }

    @Test
    @DisplayName("搜索词意图：只有搜索行为的用户也能个性化，命中商品标为 search 并带关键词理由")
    void searchIntentDrivesRecommendation() {
        when(spuMapper.listAll()).thenReturn(List.of(
                spu(11, 1, 3000, "星耀游戏本 15.6 英寸", 0, 0),
                spu(12, 1, 3200, "星耀轻薄本 14 英寸", 0, 0),
                spu(13, 2, 200, "逸彩降噪耳机", 0, 0),
                spu(14, 2, 260, "逸彩蓝牙耳机", 0, 0)
        ));
        when(behaviorMapper.listRecentForRecommendation(anyInt())).thenReturn(List.of(
                search(1L, null, "打游戏用的电脑", 1)
        ));

        RecommendResultVO res = service.recommend(1L, null, 1, null, null, false);

        assertTrue(res.getPersonalized(), "只有搜索行为也应走个性化");
        assertTrue(ids(res).contains(11L), "命中「游戏」的游戏本应被推荐");
        RecommendItemVO hit = res.getItems().stream()
                .filter(i -> Long.valueOf(11L).equals(i.getId())).findFirst().orElseThrow();
        assertEquals("search", hit.getSource());
        assertTrue(hit.getReason().contains("打游戏用的电脑"));
    }

    @Test
    @DisplayName("搜索词命中：品类词能把冷门商品顶到更热门商品之前")
    void searchKeywordMatchesSpuName() {
        when(spuMapper.listAll()).thenReturn(List.of(
                // 冰箱：搜索命中，销量略低
                Spu.builder().id(21L).name("星耀 520L 冰箱").categoryId(3L).categoryName("家用电冰箱")
                        .minPrice(BigDecimal.valueOf(2999)).maxPrice(BigDecimal.valueOf(2999))
                        .mainImage("img").status(1).saleCount(10).commentCount(0)
                        .isNew(0).isHot(0).build(),
                // 洗衣机：搜索不命中，销量稍高
                Spu.builder().id(22L).name("星耀洗衣机").categoryId(3L).categoryName("生活电器")
                        .minPrice(BigDecimal.valueOf(1999)).maxPrice(BigDecimal.valueOf(1999))
                        .mainImage("img").status(1).saleCount(20).commentCount(0)
                        .isNew(0).isHot(0).build()
        ));
        when(behaviorMapper.listRecentForRecommendation(anyInt())).thenReturn(List.of(
                search(2L, null, "冰箱", 1)
        ));

        RecommendResultVO res = service.recommend(2L, null, 1, null, null, false);

        assertEquals(1, res.getItems().size());
        assertEquals(21L, res.getItems().get(0).getId(), "命中搜索词的冰箱应排第一");
        assertEquals("search", res.getItems().get(0).getSource());
    }

    @Test
    @DisplayName("搜索命中的下架商品不进入推荐")
    void searchHitExcludesOffShelf() {
        when(spuMapper.listAll()).thenReturn(List.of(
                Spu.builder().id(31L).name("星耀洗衣机").categoryId(3L).categoryName("生活电器")
                        .minPrice(BigDecimal.valueOf(1999)).maxPrice(BigDecimal.valueOf(1999))
                        .mainImage("img").status(1).saleCount(999).commentCount(80)
                        .isNew(0).isHot(1).build(),
                Spu.builder().id(32L).name("星耀 610L 冰箱").categoryId(4L).categoryName("家用电冰箱")
                        .minPrice(BigDecimal.valueOf(4999)).maxPrice(BigDecimal.valueOf(4999))
                        .mainImage("img").status(0).saleCount(5).commentCount(2).build()
        ));
        when(behaviorMapper.listRecentForRecommendation(anyInt())).thenReturn(List.of(
                search(3L, null, "冰箱", 1)
        ));

        RecommendResultVO res = service.recommend(3L, null, 2, null, null, false);

        assertFalse(ids(res).contains(32L), "下架商品不应因搜索命中被推荐");
        assertTrue(ids(res).contains(31L), "在售商品应正常返回");
    }

    @Test
    @DisplayName("搜索词与商品名无关：不产生意图分，行为画像为空时回落冷启动")
    void unmatchedSearchFallsBackToColdStart() {
        when(spuMapper.listAll()).thenReturn(List.of(
                spu(21, 3, 2999, "星耀 520L 冰箱", 0, 0)
        ));
        when(behaviorMapper.listRecentForRecommendation(anyInt())).thenReturn(List.of(
                search(2L, null, "完全无关的词", 1)
        ));

        RecommendResultVO res = service.recommend(2L, null, 1, null, null, false);

        assertFalse(res.getPersonalized());
        assertEquals("popular", res.getStrategy());
    }

    @Test
    @DisplayName("搜索命中的商品若已被浏览，仍按已交互排除")
    void searchIntentRespectsInteracted() {
        when(spuMapper.listAll()).thenReturn(List.of(
                spu(11, 1, 3000, "星耀游戏本 15.6 英寸", 0, 0),
                spu(12, 1, 3200, "星耀轻薄本 14 英寸", 0, 0)
        ));
        when(behaviorMapper.listRecentForRecommendation(anyInt())).thenReturn(List.of(
                search(1L, null, "游戏本", 1),
                bh(1L, null, 11, "view_item", 1)
        ));

        RecommendResultVO res = service.recommend(1L, null, 2, null, null, false);

        assertFalse(ids(res).contains(11L), "已浏览商品不应因搜索命中重新出现");
    }

    @Test
    @DisplayName("A/B 分桶：同一用户多次请求落同一桶并随结果返回，无身份时不进实验")
    void abBucketExposedAndStable() {
        RecommendProperties props = new RecommendProperties();
        props.getAb().setEnabled(true);
        RecommendServiceImpl svc = new RecommendServiceImpl(
                behaviorMapper, spuMapper, props, esClientProvider, esOpsProvider);
        when(behaviorMapper.listRecentForRecommendation(anyInt())).thenReturn(List.of(
                bh(7L, null, 1, "view_item", 1)));

        String first = svc.recommend(7L, null, 5, null, null, false).getAbBucket();
        String second = svc.recommend(7L, null, 5, null, null, false).getAbBucket();

        assertNotNull(first);
        assertTrue("A".equals(first) || "B".equals(first));
        assertEquals(first, second, "同一用户应稳定落在同一桶");
        assertNull(svc.recommend(null, null, 5, null, null, false).getAbBucket(),
                "无用户无设备的请求不参与实验");
    }

    private static UserBehavior exposure(Long userId, String deviceId, String scene, String ids, int daysAgo) {
        return UserBehavior.builder()
                .userId(userId).deviceId(deviceId == null ? "" : deviceId)
                .eventType("view_item_list").scene(scene)
                .extra("{\"itemIds\":[" + ids + "]}")
                .eventTime(LocalDateTime.now().minusDays(daysAgo))
                .build();
    }

    private static Spu hotSpu(long id, long cat) {
        return Spu.builder().id(id).name("热销商品" + id).categoryId(cat).categoryName("分类" + cat)
                .minPrice(BigDecimal.valueOf(199)).maxPrice(BigDecimal.valueOf(199))
                .mainImage("img").status(1).saleCount(999).commentCount(80)
                .isNew(0).isHot(1).build();
    }

    private static Spu plainSpu(long id, long cat) {
        return Spu.builder().id(id).name("普通商品" + id).categoryId(cat).categoryName("分类" + cat)
                .minPrice(BigDecimal.valueOf(199)).maxPrice(BigDecimal.valueOf(199))
                .mainImage("img").status(1).saleCount(0).commentCount(0)
                .isNew(0).isHot(0).build();
    }

    @Test
    @DisplayName("曝光未点击：推荐位反复曝光但从未点击的商品让位给未曝光商品")
    void exposureFatigueDemotesIgnoredItem() {
        when(spuMapper.listAll()).thenReturn(List.of(hotSpu(41, 1), plainSpu(42, 1)));
        when(behaviorMapper.listRecentForRecommendation(anyInt())).thenReturn(List.of(
                exposure(1L, null, "recommend_home", "41", 1),
                exposure(1L, null, "recommend_home", "41", 1),
                exposure(1L, null, "recommend_home", "41", 1),
                exposure(1L, null, "recommend_home", "41", 1)
        ));

        RecommendResultVO res = service.recommend(1L, null, 1, null, null, false);

        assertTrue(res.getPersonalized(), "只有曝光行为也应走个性化");
        assertEquals(42L, res.getItems().get(0).getId(), "反复曝光未点击的商品应被降权");
    }

    @Test
    @DisplayName("凑单场景 includeInteracted=true 时不施加曝光惩罚")
    void exposureFatigueSkippedForCartScene() {
        when(spuMapper.listAll()).thenReturn(List.of(hotSpu(41, 1), plainSpu(42, 1)));
        when(behaviorMapper.listRecentForRecommendation(anyInt())).thenReturn(List.of(
                exposure(1L, null, "recommend_cart", "41", 1),
                exposure(1L, null, "recommend_cart", "41", 1),
                bh(1L, null, 41, "view_item", 1)
        ));

        RecommendResultVO res = service.recommend(1L, null, 1, null, null, true);

        assertEquals(41L, res.getItems().get(0).getId(), "凑单场景不应对已交互商品施加曝光疲劳");
    }

    @Test
    @DisplayName("曝光 extra 不含商品 ID 时忽略，不产生疲劳画像")
    void unparsableExposureIgnored() {
        when(spuMapper.listAll()).thenReturn(List.of(hotSpu(41, 1), plainSpu(42, 1)));
        when(behaviorMapper.listRecentForRecommendation(anyInt())).thenReturn(List.of(
                UserBehavior.builder().userId(1L).deviceId("")
                        .eventType("view_item_list").scene("home")
                        .extra("{\"sortBy\":\"default\",\"page\":1}")
                        .eventTime(LocalDateTime.now().minusDays(1)).build()
        ));

        RecommendResultVO res = service.recommend(1L, null, 1, null, null, false);

        assertFalse(res.getPersonalized(), "无商品 ID 的曝光不构成画像");
        assertEquals("popular", res.getStrategy());
        assertEquals(41L, res.getItems().get(0).getId(), "热销商品仍按热度排第一");
    }

    // ===================== 语义向量召回 =====================

    @Test
    @DisplayName("向量召回：CF/内容信号薄弱时命中商品带 vector 来源")
    void vectorReasonShownForWeakSignals() throws IOException {
        when(behaviorMapper.listRecentForRecommendation(anyInt())).thenReturn(List.of(
                bh(1L, null, 1, "view_item", 0),
                bh(1L, null, 2, "view_item", 1)
        ));
        stubItemVectors(Map.of(
                1L, new double[]{1, 0, 0},
                2L, new double[]{0.9, 0.1, 0},
                4L, new double[]{0, 1, 0}
        ));
        // 高分命中之外混入三类脏数据：未知 id、非数字 id、无分数，均应被丢弃
        stubKnnHits(List.of(
                knnHit("4", 0.92),
                knnHit("999", 0.95),
                knnHit("abc", 0.80),
                knnHit("5", null)
        ));

        RecommendResultVO res = service.recommend(1L, null, 10, null, null, false);

        RecommendItemVO item4 = res.getItems().stream()
                .filter(i -> i.getId() == 4L).findFirst().orElseThrow();
        assertEquals("vector", item4.getSource());
        assertTrue(item4.getReason().contains("和你最近浏览"));
        assertTrue(res.getNote().contains("融合语义向量召回"));
    }

    @Test
    @DisplayName("向量召回：kNN 分数低于阈值时不出向量来源")
    void lowKnnScoreIsFiltered() throws IOException {
        when(behaviorMapper.listRecentForRecommendation(anyInt())).thenReturn(List.of(
                bh(1L, null, 1, "view_item", 0),
                bh(1L, null, 2, "view_item", 1)
        ));
        stubItemVectors(Map.of(
                1L, new double[]{1, 0, 0},
                2L, new double[]{0.9, 0.1, 0}
        ));
        stubKnnHits(List.of(knnHit("4", 0.60)));

        RecommendResultVO res = service.recommend(1L, null, 10, null, null, false);

        assertTrue(res.getItems().stream().noneMatch(i -> "vector".equals(i.getSource())));
        RecommendItemVO item4 = res.getItems().stream()
                .filter(i -> i.getId() == 4L).findFirst().orElseThrow();
        assertEquals("popular", item4.getSource(), "低分命中被过滤，回落到热度理由");
        assertFalse(res.getNote().contains("融合语义向量召回"));
    }

    @Test
    @DisplayName("门控：强 CF 候选即使命中向量也保留 cf 来源")
    void strongCfSuppressesVectorLabel() throws IOException {
        when(behaviorMapper.listRecentForRecommendation(anyInt())).thenReturn(List.of(
                bh(1L, null, 1, "view_item", 0),
                bh(2L, null, 1, "view_item", 0),
                bh(2L, null, 3, "view_item", 1)
        ));
        stubItemVectors(Map.of(1L, new double[]{1, 0, 0}));
        stubKnnHits(List.of(knnHit("3", 0.95)));

        RecommendResultVO res = service.recommend(1L, null, 10, null, null, false);

        RecommendItemVO item3 = res.getItems().stream()
                .filter(i -> i.getId() == 3L).findFirst().orElseThrow();
        assertEquals("cf", item3.getSource());
        assertTrue(item3.getReason().contains("因为你浏览过"));
    }

    @Test
    @DisplayName("kNN 异常：推荐正常返回，向量召回降级")
    void knnFailureDegrades() throws IOException {
        when(behaviorMapper.listRecentForRecommendation(anyInt())).thenReturn(List.of(
                bh(1L, null, 1, "view_item", 0),
                bh(1L, null, 2, "view_item", 1)
        ));
        stubItemVectors(Map.of(
                1L, new double[]{1, 0, 0},
                2L, new double[]{0.9, 0.1, 0}
        ));
        stubKnnFailure();

        RecommendResultVO res = service.recommend(1L, null, 10, null, null, false);

        assertEquals("hybrid", res.getStrategy());
        assertFalse(res.getItems().isEmpty());
        assertTrue(res.getItems().stream().noneMatch(i -> "vector".equals(i.getSource())));
        assertFalse(res.getNote().contains("融合语义向量召回"));
    }

    @Test
    @DisplayName("向量加载异常：模型降级为纯离线推荐")
    void vectorLoadFailureDegrades() {
        when(behaviorMapper.listRecentForRecommendation(anyInt())).thenReturn(List.of(
                bh(1L, null, 1, "view_item", 0)
        ));
        ElasticsearchOperations esOps = mock(ElasticsearchOperations.class);
        when(esOpsProvider.getIfAvailable()).thenReturn(esOps);
        when(esOps.search(any(Query.class), eq(SpuDocument.class)))
                .thenThrow(new IllegalStateException("es ops down"));

        RecommendResultVO res = service.recommend(1L, null, 10, null, null, false);

        assertEquals("hybrid", res.getStrategy());
        assertFalse(res.getItems().isEmpty());
        assertFalse(res.getNote().contains("融合语义向量召回"));
    }

    @Test
    @DisplayName("seed 冷启动：同类目向量相似度驱动 item 来源")
    void seedVectorRecallColdStart() throws IOException {
        when(behaviorMapper.listRecentForRecommendation(anyInt())).thenReturn(List.of());
        stubItemVectors(Map.of(1L, new double[]{1, 0, 0}));
        stubKnnHits(List.of(knnHit("2", 0.90)));

        RecommendResultVO res = service.recommend(null, null, 10, 1L, null, false);

        assertEquals("item", res.getStrategy());
        assertFalse(res.getPersonalized());
        RecommendItemVO item2 = res.getItems().stream()
                .filter(i -> i.getId() == 2L).findFirst().orElseThrow();
        assertEquals("item", item2.getSource());
        assertTrue(item2.getReason().contains("和你在看的「商品A」相似"));
    }

    @Test
    @DisplayName("vectorEnabled=false：完全不触达 ES")
    void vectorDisabledSkipsEs() {
        RecommendProperties off = new RecommendProperties();
        off.setVectorEnabled(false);
        RecommendServiceImpl offline = new RecommendServiceImpl(
                behaviorMapper, spuMapper, off, esClientProvider, esOpsProvider);
        when(behaviorMapper.listRecentForRecommendation(anyInt())).thenReturn(List.of(
                bh(1L, null, 1, "view_item", 0)
        ));

        RecommendResultVO res = offline.recommend(1L, null, 10, null, null, false);

        assertEquals("hybrid", res.getStrategy());
        verifyNoInteractions(esClientProvider, esOpsProvider);
    }

    // ===================== UserCF 相似用户 =====================

    @Test
    @DisplayName("UserCF：相似用户交互过的跨类目商品被召回，带 usercf 来源与理由")
    void userCfRecommendsNeighborItem() {
        when(behaviorMapper.listRecentForRecommendation(anyInt())).thenReturn(List.of(
                bh(1L, null, 1, "view_item", 0),
                bh(1L, null, 2, "view_item", 0),
                bh(1L, null, 3, "view_item", 0),
                bh(2L, null, 1, "view_item", 0),
                bh(2L, null, 2, "view_item", 0),
                bh(2L, null, 4, "view_item", 0),
                bh(2L, null, 5, "view_item", 0)
        ));

        RecommendResultVO res = service.recommend(1L, null, 10, null, null, false);

        assertTrue(res.getPersonalized());
        RecommendItemVO item4 = res.getItems().stream()
                .filter(i -> i.getId() == 4L).findFirst().orElseThrow();
        assertEquals("usercf", item4.getSource());
        assertTrue(item4.getReason().contains("兴趣相似"));
        assertFalse(ids(res).contains(1L), "已交互商品不应出现");
        assertFalse(ids(res).contains(2L));
        assertFalse(ids(res).contains(3L));
    }

    @Test
    @DisplayName("UserCF 门槛：画像商品数不足 3 不产生相似用户，不出现 usercf 来源")
    void userCfSkippedForSmallProfiles() {
        when(behaviorMapper.listRecentForRecommendation(anyInt())).thenReturn(List.of(
                bh(1L, null, 1, "view_item", 0),
                bh(1L, null, 2, "view_item", 0),
                bh(2L, null, 1, "view_item", 0),
                bh(2L, null, 2, "view_item", 0),
                bh(2L, null, 4, "view_item", 0)
        ));

        RecommendResultVO res = service.recommend(1L, null, 10, null, null, false);

        assertTrue(res.getItems().stream().noneMatch(i -> "usercf".equals(i.getSource())));
    }

    @Test
    @DisplayName("userCfWeight=0：关闭 UserCF 路，不出 usercf 来源")
    void userCfDisabledByWeight() {
        RecommendProperties off = new RecommendProperties();
        off.getAb().setEnabled(false);
        off.setUserCfWeight(0.0);
        RecommendServiceImpl svc = new RecommendServiceImpl(
                behaviorMapper, spuMapper, off, esClientProvider, esOpsProvider);
        when(behaviorMapper.listRecentForRecommendation(anyInt())).thenReturn(List.of(
                bh(1L, null, 1, "view_item", 0),
                bh(1L, null, 2, "view_item", 0),
                bh(1L, null, 3, "view_item", 0),
                bh(2L, null, 1, "view_item", 0),
                bh(2L, null, 2, "view_item", 0),
                bh(2L, null, 4, "view_item", 0),
                bh(2L, null, 5, "view_item", 0)
        ));

        RecommendResultVO res = svc.recommend(1L, null, 10, null, null, false);

        assertFalse(res.getItems().isEmpty());
        assertTrue(res.getItems().stream().noneMatch(i -> "usercf".equals(i.getSource())));
    }
}