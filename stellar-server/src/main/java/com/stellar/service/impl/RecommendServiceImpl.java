package com.stellar.service.impl;

import co.elastic.clients.elasticsearch.ElasticsearchClient;
import co.elastic.clients.elasticsearch._types.query_dsl.Query;
import co.elastic.clients.elasticsearch.core.SearchResponse;
import co.elastic.clients.elasticsearch.core.search.Hit;
import co.elastic.clients.json.JsonData;
import com.stellar.entity.Spu;
import com.stellar.mapper.SpuMapper;
import com.stellar.mapper.UserBehaviorMapper;
import com.stellar.properties.RecommendProperties;
import com.stellar.service.RecommendService;
import com.stellar.vo.RecommendItemVO;
import com.stellar.vo.RecommendResultVO;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.data.elasticsearch.core.ElasticsearchOperations;
import org.springframework.stereotype.Service;

import java.math.BigDecimal;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.stream.Collectors;

import static com.stellar.service.impl.RecommendSupport.DEVICE_PREFIX;
import static com.stellar.service.impl.RecommendSupport.USER_PREFIX;
import static com.stellar.service.impl.RecommendSupport.normalize;
import static com.stellar.service.impl.RecommendSupport.priceAbove;
import static com.stellar.service.impl.RecommendSupport.priceAffinity;

/**
 * 轻量混合推荐：
 *   0) 搜索意图：search 事件的关键词与商品名称/副标题做 bigram 覆盖率匹配，
 *      命中商品作为显式意图信号并入内容分，且不计入“已交互”集合；
 *   0.5) 曝光负反馈：view_item_list 里出现过但从未交互的商品适度降权（推荐位曝光权重高于普通列表）；
 *   1) ItemCF：view=1 / cart=3 / favorite=4 / order=5，30 天半衰，item-item 余弦相似度；
 *   2) 内容偏好：用户/设备历史类目分布 + 价格带亲和度；
 *   3) 热度兜底：行为热度 + 销量/评论/新品/热卖标记；
 *   4) 语义向量召回：画像商品加权向量 + ES nameVec kNN，门控重排（仅补 CF/内容信号
 *      薄弱的位置）并扩展跨类目候选；详情页 seed 商品同时融合 seed 向量的同类目 kNN 相似度；
 *   4.5) UserCF：画像间余弦相似度，相似用户交互过的商品加权累加（第六路，画像商品数不足
 *      或无相似邻居时该路自动关闭）；
 *   5) 详情页 seed 商品：优先使用 seed 的 item-to-item 相似度，缺失时退回类目/价格兜底；
 *   6) 游客：有 device_id 行为时按设备画像个性化，否则走热度。
 *
 * 模型在内存中惰性构建，刷新间隔与融合权重见 {@link RecommendProperties}。
 * ES 不可用或商品无向量时，向量召回自动跳过，退化为纯行为/内容/热度融合。
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class RecommendServiceImpl implements RecommendService {

    /** 门控系数：内容分达到该比例即视为"信号已强"，抑制向量加分。 */
    private static final double VECTOR_GATE_CONTENT_FACTOR = 0.8;

    /** 搜索意图分（归一化后）达到该值才把来源标注为 search */
    private static final double SEARCH_SOURCE_MIN = 0.30;

    private final UserBehaviorMapper behaviorMapper;
    private final SpuMapper spuMapper;
    private final RecommendProperties props;
    /** ES 相关 bean 由 stellar.elasticsearch.enabled 条件装配，用 Provider 保证 ES 关闭时仍可启动。 */
    private final ObjectProvider<ElasticsearchClient> esClientProvider;
    private final ObjectProvider<ElasticsearchOperations> esOpsProvider;

    @Value("${stellar.elasticsearch.index-prefix:stellar}")
    private String indexPrefix = "stellar";

    private volatile RecommendModel model;
    private volatile long modelAt;
    private final Object modelLock = new Object();

    @Override
    public RecommendResultVO recommend(Long userId, String deviceId, int limit,
                                       Long seedSpuId, BigDecimal maxPrice, boolean includeInteracted) {
        int n = Math.max(1, Math.min(limit, props.getMaxLimit()));
        RecommendModel m = getModel();
        long now = System.currentTimeMillis();
        Spu seed = seedSpuId == null ? null : m.spuById.get(seedSpuId);
        String profileKey = resolveProfileKey(m, userId, deviceId);
        Bucket bucket = resolveBucket(userId, deviceId);

        if (profileKey != null) {
            return hybrid(m, profileKey, userId, n, now, seed, maxPrice, includeInteracted,
                    bucket.variant, bucket.name);
        }
        return coldStart(m, userId, deviceId, n, now, seed, maxPrice, bucket.name);
    }

    /** A/B 分桶结果：name 用于埋点（A/B/null），variant 决定本次打分权重 */
    private static final class Bucket {
        final String name;
        final RecommendProperties.Variant variant;

        Bucket(String name, RecommendProperties.Variant variant) {
            this.name = name;
            this.variant = variant;
        }
    }

    /**
     * 按 user_id 稳定分桶，游客退回 device_id。
     * 实验关闭或无法分桶（无用户无设备）时走全局权重，而不是对照组——
     * 否则「关掉实验」会意外把线上切回旧配置。
     */
    private Bucket resolveBucket(Long userId, String deviceId) {
        RecommendProperties.Ab ab = props.getAb();
        if (!ab.isEnabled()) return new Bucket(null, globalVariant());
        String key = userId != null ? "u" + userId
                : (deviceId == null || deviceId.isBlank() ? null : "d" + deviceId);
        if (key == null) return new Bucket(null, globalVariant());
        int pct = bucketPercent(key, ab.getSalt());
        if (pct < ab.getControlPercent()) return new Bucket("A", ab.getControl());
        return new Bucket("B", ab.getExperiment());
    }

    private RecommendProperties.Variant globalVariant() {
        return new RecommendProperties.Variant(
                props.getCfWeight(), props.getContentWeight(), props.getPopularWeight(),
                props.getSearchIntentWeight(), props.getSeedWeight(), props.getCrossCategoryCfWeight());
    }

    /**
     * 0-99 的稳定分桶值，独立出来便于单测验证分布。
     * 用 SHA-256 而不是 String.hashCode：后者对“salt-1/salt-2”这类后缀差异几乎不敏感
     * （实测换盐值只有 6/200 用户换组），盐值就失去了重新洗桶的作用。
     */
    static int bucketPercent(String key, String salt) {
        try {
            MessageDigest digest = MessageDigest.getInstance("SHA-256");
            byte[] bytes = digest.digest((salt + "|" + key).getBytes(StandardCharsets.UTF_8));
            int value = ((bytes[0] & 0xFF) << 24) | ((bytes[1] & 0xFF) << 16)
                    | ((bytes[2] & 0xFF) << 8) | (bytes[3] & 0xFF);
            return Math.floorMod(value, 100);
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException("SHA-256 不可用", e);
        }
    }

    private String resolveProfileKey(RecommendModel m, Long userId, String deviceId) {
        if (userId != null) {
            String key = USER_PREFIX + userId;
            if (hasProfile(m, key)) return key;
        }
        if (deviceId != null && !deviceId.isBlank()) {
            String key = DEVICE_PREFIX + deviceId;
            if (hasProfile(m, key)) return key;
        }
        return null;
    }

    /** 行为画像、搜索意图、曝光疲劳任一非空，就足以走个性化（只逛不点的用户也能避开疲劳商品） */
    private static boolean hasProfile(RecommendModel m, String key) {
        Map<Long, Double> scores = m.profileItem.get(key);
        if (scores != null && !scores.isEmpty()) return true;
        Map<Long, Double> intent = m.profileSearch.get(key);
        if (intent != null && !intent.isEmpty()) return true;
        Map<Long, Double> fatigue = m.profileFatigue.get(key);
        return fatigue != null && !fatigue.isEmpty();
    }

    // ===================== 个性化：item-to-item + CF + 内容 + 热度 =====================

    private RecommendResultVO hybrid(RecommendModel m, String profileKey, Long userId, int n,
                                     long now, Spu seed, BigDecimal maxPrice, boolean includeInteracted,
                                     RecommendProperties.Variant variant, String bucket) {
        Map<Long, Double> profileItems = m.profileItem.getOrDefault(profileKey, Map.of());
        // 凑单场景允许“看过但没买”的商品重新出现；普通推荐仍严格排除已交互
        Set<Long> interacted = includeInteracted ? Set.of() : profileItems.keySet();
        Long seedId = seed == null ? null : seed.getId();

        Map<Long, Double> cf = new HashMap<>();
        Map<Long, Long> cfSource = new HashMap<>();
        Map<Long, Double> cfSourceWeight = new HashMap<>();
        for (Map.Entry<Long, Double> ue : profileItems.entrySet()) {
            Long sourceId = ue.getKey();
            double sourceScore = ue.getValue();
            Map<Long, Double> similar = m.itemSimilar.get(sourceId);
            if (similar == null) continue;
            for (Map.Entry<Long, Double> se : similar.entrySet()) {
                Long candidate = se.getKey();
                if (interacted.contains(candidate) || !m.activeIds.contains(candidate)
                        || Objects.equals(candidate, seedId)) continue;
                Spu candidateSpu = m.spuById.get(candidate);
                if (priceAbove(candidateSpu, maxPrice)) continue;
                Spu sourceSpu = m.spuById.get(sourceId);
                boolean sameCategory = sourceSpu != null && candidateSpu != null
                        && Objects.equals(sourceSpu.getCategoryId(), candidateSpu.getCategoryId());
                double contribution = sourceScore * se.getValue()
                        * (sameCategory ? 1.0 : variant.getCrossCategoryWeight());
                cf.merge(candidate, contribution, Double::sum);
                if (contribution > cfSourceWeight.getOrDefault(candidate, 0.0)) {
                    cfSourceWeight.put(candidate, contribution);
                    cfSource.put(candidate, sourceId);
                }
            }
        }

        // 搜索意图独立成一路，不并入 profileItem：搜过但没点开的商品不应被视为“已交互”
        Map<Long, Double> intent = new HashMap<>(m.profileSearch.getOrDefault(profileKey, Map.of()));
        Map<Long, String> intentKeyword = m.profileSearchKeyword.getOrDefault(profileKey, Map.of());
        normalize(intent);
        // 凑单场景以凑金额为先，不施加曝光疲劳惩罚
        Map<Long, Double> fatigue = includeInteracted
                ? Map.of() : m.profileFatigue.getOrDefault(profileKey, Map.of());

        Map<Long, Double> seedSim = buildSeedSimilarity(m, seed, interacted, maxPrice);
        Map<Long, Double> profileCats = m.profileCategory.getOrDefault(profileKey, Map.of());
        double avgPrice = m.profileAvgPrice.getOrDefault(profileKey, 0.0);
        Map<Long, Double> content = new HashMap<>();
        Map<Long, Double> pop = new HashMap<>();
        for (Spu s : m.activeItems) {
            Long id = s.getId();
            if (interacted.contains(id) || Objects.equals(id, seedId) || priceAbove(s, maxPrice)) continue;
            double catScore = profileCats.getOrDefault(s.getCategoryId(), 0.0);
            double priceAffinity = priceAffinity(s.getMinPrice(), avgPrice);
            content.put(id, 0.8 * catScore + 0.2 * priceAffinity);
            pop.put(id, Math.log1p(m.popularity.getOrDefault(id, 0.0)));
        }
        normalize(cf);
        normalize(seedSim);
        normalize(content);
        normalize(pop);

        // 语义向量召回：画像加权向量 → ES kNN；空结果时完全退化为原融合逻辑
        Map<Long, Double> vec = profileVectorRecall(m, profileKey, interacted, seedId, maxPrice);
        // UserCF 第六路：相似用户交互过的商品加权累加；无相似邻居时为空，该路自动关闭
        Map<Long, Double> ucf = userCfRecall(m, profileKey, interacted, seedId, maxPrice);

        Set<Long> candidates = new HashSet<>();
        candidates.addAll(cf.keySet());
        candidates.addAll(seedSim.keySet());
        candidates.addAll(content.keySet());
        // 搜索命中的商品可能是“搜过的词里有、但从未点开”的，仍需遵守已交互排除与在售校验
        for (Long id : intent.keySet()) {
            if (!interacted.contains(id) && m.activeIds.contains(id)) candidates.add(id);
        }
        candidates.addAll(pop.keySet());
        candidates.addAll(vec.keySet());
        candidates.addAll(ucf.keySet());

        boolean hasSeedSim = !seedSim.isEmpty();
        // 只有候选池里真的存在“未被交互”的意图商品时才启用意图路：
        // 搜索后点进去看过的商品已被排除，此时再分配权重只会压低所有分数而不改变排序
        boolean hasIntent = false;
        for (Long id : intent.keySet()) {
            Spu is = m.spuById.get(id);
            if (is == null || interacted.contains(id) || !m.activeIds.contains(id)) continue;
            if (priceAbove(is, maxPrice)) continue;
            hasIntent = true;
            break;
        }
        double cfW = variant.getCfWeight();
        double contentW = variant.getContentWeight();
        double popW = variant.getPopularWeight();
        double seedW = variant.getSeedWeight();
        // 搜索意图作为独立的第四路参与融合：直接加进 content 再做全局归一化会把类目偏好整体压扁
        double intentW = hasIntent ? variant.getSearchIntentWeight() : 0.0;
        // 向量召回作为第五路，仅在 CF/内容信号薄弱位置生效（权重全局共享，不随 A/B 变体变化）
        double vecW = vec.isEmpty() ? 0.0 : props.getVectorWeight();
        // 相似用户作为第六路：纯加性、不加门控（离线留一法验证 0.2~0.3 权重区间稳定为正）
        double ucfW = ucf.isEmpty() ? 0.0 : props.getUserCfWeight();
        double baseSum = cfW + contentW + popW + intentW + vecW + ucfW;
        double restScale = baseSum > 0 ? Math.max(0.0, 1.0 - seedW) / baseSum : 0.0;
        double plainScale = baseSum > 0 ? 1.0 / baseSum : 0.0;

        List<Map.Entry<Long, Double>> ranked = new ArrayList<>();
        for (Long id : candidates) {
            Spu s = m.spuById.get(id);
            double catPref = s == null ? 0.0 : profileCats.getOrDefault(s.getCategoryId(), 0.0);
            double cfN = cf.getOrDefault(id, 0.0);
            double contentN = content.getOrDefault(id, 0.0);
            double popN = pop.getOrDefault(id, 0.0);
            // 门控：CF/内容信号越强，向量加分越少——向量只补信号薄弱的位置，
            // 避免扰动已有强共现的排序（离线评估：纯加性会小幅拉低 Recall@10）。
            double vecBoost = vecW * vec.getOrDefault(id, 0.0)
                    * (1.0 - Math.min(1.0, Math.max(cfN, contentN * VECTOR_GATE_CONTENT_FACTOR)));
            double base = cfW * cfN + contentW * contentN + popW * popN
                    + intentW * intent.getOrDefault(id, 0.0) + vecBoost
                    + ucfW * ucf.getOrDefault(id, 0.0);
            double score;
            if (hasSeedSim) {
                score = seedW * seedSim.getOrDefault(id, 0.0) + restScale * base;
            } else {
                score = plainScale * base;
                if (seed != null) score *= seedMultiplier(seed, s);
            }
            score *= props.getCategoryPriorBase() + props.getCategoryPriorWeight() * catPref;
            if (!fatigue.isEmpty()) {
                double f = fatigue.getOrDefault(id, 0.0);
                if (f > 0) score *= fatigueFactor(f);
            }
            ranked.add(Map.entry(id, score));
        }
        ranked.sort(Map.Entry.<Long, Double>comparingByValue().reversed());

        List<RecommendItemVO> items = pickDiverse(m, ranked, n, cf, content, pop, seedSim, vec, ucf, cfSource,
                intent, intentKeyword, seed);
        String note = (profileKey.startsWith(DEVICE_PREFIX)
                ? "基于本设备的浏览/加购行为的混合推荐"
                : "基于近期浏览/加购/收藏/下单行为的混合推荐")
                + (vec.isEmpty() ? "" : "，融合语义向量召回");
        return RecommendResultVO.builder()
                .items(items)
                .strategy(hasSeedSim ? "item" : "hybrid")
                .personalized(true)
                .userId(userId)
                .generatedAt(now)
                .note(note)
                .abBucket(bucket)
                .build();
    }

    // ===================== 冷启动：seed 相似度 / 热度 + 类目多样性 =====================

    private RecommendResultVO coldStart(RecommendModel m, Long userId, String deviceId, int n,
                                        long now, Spu seed, BigDecimal maxPrice, String bucket) {
        Long seedId = seed == null ? null : seed.getId();
        Map<Long, Double> seedSim = buildSeedSimilarity(m, seed, Set.of(), maxPrice);
        Map<Long, Double> pop = new HashMap<>();
        List<Map.Entry<Long, Double>> ranked = new ArrayList<>();

        if (!seedSim.isEmpty()) {
            normalize(seedSim);
            for (Spu s : m.activeItems) {
                if (Objects.equals(s.getId(), seedId) || priceAbove(s, maxPrice)) continue;
                pop.put(s.getId(), Math.log1p(m.popularity.getOrDefault(s.getId(), 0.0)));
            }
            normalize(pop);
            for (Spu s : m.activeItems) {
                if (Objects.equals(s.getId(), seedId) || priceAbove(s, maxPrice)) continue;
                double score = 0.70 * seedSim.getOrDefault(s.getId(), 0.0)
                        + 0.30 * pop.getOrDefault(s.getId(), 0.0);
                ranked.add(Map.entry(s.getId(), score));
            }
        } else {
            for (Spu s : m.activeItems) {
                if (Objects.equals(s.getId(), seedId) || priceAbove(s, maxPrice)) continue;
                double score = Math.log1p(m.popularity.getOrDefault(s.getId(), 0.0));
                if (seed != null) score *= seedMultiplier(seed, s);
                pop.put(s.getId(), score);
                ranked.add(Map.entry(s.getId(), score));
            }
        }
        ranked.sort(Map.Entry.<Long, Double>comparingByValue().reversed());

        Map<Long, Double> empty = Map.of();
        Map<Long, Long> emptySource = Map.of();
        List<RecommendItemVO> items = pickDiverse(m, ranked, n, empty, empty, pop, seedSim, empty, empty, emptySource,
                empty, Map.of(), seed);
        String note;
        if (!seedSim.isEmpty()) {
            note = "暂无行为数据：根据相似商品与热度推荐";
        } else if (userId == null && (deviceId == null || deviceId.isBlank())) {
            note = "游客模式：按热度推荐";
        } else {
            note = "暂无行为数据：先按热度推荐";
        }
        return RecommendResultVO.builder()
                .items(items)
                .strategy(seedSim.isEmpty() ? "popular" : "item")
                .personalized(false)
                .userId(userId)
                .generatedAt(now)
                .note(note)
                .abBucket(bucket)
                .build();
    }

    // ===================== 排序、多样性、理由 =====================

    private List<RecommendItemVO> pickDiverse(RecommendModel m,
                                             List<Map.Entry<Long, Double>> ranked,
                                             int n,
                                             Map<Long, Double> cf,
                                             Map<Long, Double> content,
                                             Map<Long, Double> pop,
                                             Map<Long, Double> seedSim,
                                             Map<Long, Double> vec,
                                             Map<Long, Double> ucf,
                                             Map<Long, Long> cfSource,
                                             Map<Long, Double> intent,
                                             Map<Long, String> intentKeyword,
                                             Spu seed) {
        List<RecommendItemVO> out = new ArrayList<>(n);
        Set<Long> picked = new HashSet<>();
        Map<Long, Integer> catCount = new HashMap<>();

        for (Map.Entry<Long, Double> e : ranked) {
            if (out.size() >= n) break;
            Spu s = m.spuById.get(e.getKey());
            if (s == null) continue;
            int used = catCount.getOrDefault(s.getCategoryId(), 0);
            if (used >= props.getMaxPerCategory()) continue;
            out.add(toVO(m, s, e.getValue(), cf, content, pop, seedSim, vec, ucf, cfSource,
                    intent, intentKeyword, seed));
            picked.add(s.getId());
            catCount.put(s.getCategoryId(), used + 1);
        }
        if (out.size() < n) {
            for (Map.Entry<Long, Double> e : ranked) {
                if (out.size() >= n) break;
                if (picked.contains(e.getKey())) continue;
                Spu s = m.spuById.get(e.getKey());
                if (s == null) continue;
                out.add(toVO(m, s, e.getValue(), cf, content, pop, seedSim, vec, ucf, cfSource,
                        intent, intentKeyword, seed));
                picked.add(s.getId());
            }
        }
        return out;
    }

    private RecommendItemVO toVO(RecommendModel m, Spu s, double score,
                                 Map<Long, Double> cf,
                                 Map<Long, Double> content,
                                 Map<Long, Double> pop,
                                 Map<Long, Double> seedSim,
                                 Map<Long, Double> vec,
                                 Map<Long, Double> ucf,
                                 Map<Long, Long> cfSource,
                                 Map<Long, Double> intent,
                                 Map<Long, String> intentKeyword,
                                 Spu seed) {
        double seedN = seedSim.getOrDefault(s.getId(), 0.0);
        double cfN = cf.getOrDefault(s.getId(), 0.0);
        double contentN = content.getOrDefault(s.getId(), 0.0);
        double intentN = intent.getOrDefault(s.getId(), 0.0);
        double vecN = vec.getOrDefault(s.getId(), 0.0);
        double ucfN = ucf.getOrDefault(s.getId(), 0.0);
        // 理由按"门控后的有效向量贡献"判定：强 CF/内容候选不贴向量标签
        double vecEff = vecN
                * (1.0 - Math.min(1.0, Math.max(cfN, contentN * VECTOR_GATE_CONTENT_FACTOR)));
        Spu src = cfSource.containsKey(s.getId()) ? m.spuById.get(cfSource.get(s.getId())) : null;
        boolean sameCategory = src != null && Objects.equals(src.getCategoryId(), s.getCategoryId());

        String source;
        String reason;
        if (seedN > 0.05 && seed != null) {
            source = "item";
            reason = "和你在看的「" + seed.getName() + "」相似";
        } else if (intentN >= SEARCH_SOURCE_MIN && intentN >= cfN) {
            source = "search";
            String kw = intentKeyword.getOrDefault(s.getId(), "");
            reason = kw.isEmpty() ? "和你的搜索意图相关" : "因为你搜索过「" + kw + "」";
        } else if (cfN > 0.10 && sameCategory) {
            source = "cf";
            reason = "因为你浏览过「" + src.getName() + "」";
        } else if (ucfN > 0.10) {
            source = "usercf";
            reason = "和你兴趣相似的用户也浏览过";
        } else if (vecEff > 0.35) {
            source = "vector";
            reason = "和你最近浏览的商品相似";
        } else if (contentN > 0.10) {
            source = "content";
            reason = "根据你常看的「" + (s.getCategoryName() == null ? "同类商品" : s.getCategoryName()) + "」推荐";
        } else {
            source = "popular";
            reason = Integer.valueOf(1).equals(s.getIsHot()) ? "近期热卖"
                    : Integer.valueOf(1).equals(s.getIsNew()) ? "新品上架" : "大家都在看";
        }
        return RecommendItemVO.builder()
                .id(s.getId())
                .name(s.getName())
                .subTitle(s.getSubTitle())
                .mainImage(s.getMainImage())
                .minPrice(s.getMinPrice())
                .maxPrice(s.getMaxPrice())
                .saleCount(s.getSaleCount())
                .commentCount(s.getCommentCount())
                .categoryId(s.getCategoryId())
                .categoryName(s.getCategoryName())
                .reason(reason)
                .source(source)
                .score(Math.round(score * 10000.0) / 10000.0)
                .build();
    }

    // ===================== 模型构建 =====================

    private RecommendModel getModel() {
        RecommendModel m = model;
        if (m != null && System.currentTimeMillis() - modelAt <= props.getModelTtlMs()) {
            return m;
        }
        synchronized (modelLock) {
            if (model == null || System.currentTimeMillis() - modelAt > props.getModelTtlMs()) {
                model = modelBuilder().build();
                modelAt = System.currentTimeMillis();
            }
            return model;
        }
    }

    private RecommendModelBuilder modelBuilder() {
        return new RecommendModelBuilder(spuMapper, behaviorMapper, props, esOpsProvider);
    }

    // ===================== 向量召回 =====================

    /** 详情页 seed 相似度：行为共现（同类目）与 seed 向量 kNN（同类目）取 max 融合。 */
    private Map<Long, Double> buildSeedSimilarity(RecommendModel m, Spu seed,
                                                  Set<Long> interacted,
                                                  BigDecimal maxPrice) {
        if (seed == null) return Map.of();
        Map<Long, Double> out = new HashMap<>();
        Map<Long, Double> similar = m.itemSimilar.get(seed.getId());
        if (similar != null) {
            for (Map.Entry<Long, Double> e : similar.entrySet()) {
                Long candidate = e.getKey();
                if (interacted.contains(candidate) || !m.activeIds.contains(candidate)) continue;
                Spu s = m.spuById.get(candidate);
                if (s == null || !Objects.equals(seed.getCategoryId(), s.getCategoryId())) continue;
                if (priceAbove(s, maxPrice)) continue;
                out.put(candidate, e.getValue());
            }
            normalize(out);
        }
        for (Map.Entry<Long, Double> e : seedVectorRecall(m, seed, interacted, maxPrice).entrySet()) {
            out.merge(e.getKey(), props.getSeedVectorBlend() * e.getValue(), Math::max);
        }
        return out;
    }

    private Map<Long, Double> seedVectorRecall(RecommendModel m, Spu seed,
                                               Set<Long> interacted,
                                               BigDecimal maxPrice) {
        if (!props.isVectorEnabled()) return Map.of();
        float[] seedVec = m.vecById.get(seed.getId());
        if (seedVec == null) return Map.of();
        ElasticsearchClient es = esClientProvider.getIfAvailable();
        if (es == null) return Map.of();
        Set<Long> exclude = new HashSet<>(interacted);
        exclude.add(seed.getId());
        Query filter = knnFilter(exclude, maxPrice, seed.getCategoryId());
        return knnRecall(m, es, seedVec, filter);
    }

    /** 用户兴趣向量：画像 topN 商品向量的加权平均（权重 sqrt(行为分)，L2 归一化）。 */
    private float[] buildInterestVector(RecommendModel m, Map<Long, Double> profileItems) {
        List<Map.Entry<Long, Double>> top = new ArrayList<>(profileItems.entrySet());
        top.sort(Map.Entry.<Long, Double>comparingByValue().reversed());
        int limit = Math.min(top.size(), Math.max(1, props.getVectorProfileItemLimit()));
        double[] acc = null;
        for (int i = 0; i < limit; i++) {
            float[] v = m.vecById.get(top.get(i).getKey());
            if (v == null) continue;
            double w = Math.sqrt(Math.max(0.0, top.get(i).getValue()));
            if (acc == null) acc = new double[v.length];
            for (int d = 0; d < v.length; d++) acc[d] += v[d] * w;
        }
        if (acc == null) return null;
        double norm = 0.0;
        for (double v : acc) norm += v * v;
        if (norm <= 0) return null;
        norm = Math.sqrt(norm);
        float[] out = new float[acc.length];
        for (int i = 0; i < acc.length; i++) out[i] = (float) (acc[i] / norm);
        return out;
    }

    private Map<Long, Double> profileVectorRecall(RecommendModel m, String profileKey,
                                                  Set<Long> interacted, Long seedId,
                                                  BigDecimal maxPrice) {
        if (!props.isVectorEnabled() || m.vecById.isEmpty()) return Map.of();
        ElasticsearchClient es = esClientProvider.getIfAvailable();
        if (es == null) return Map.of();
        float[] qv = buildInterestVector(m, m.profileItem.getOrDefault(profileKey, Map.of()));
        if (qv == null) return Map.of();
        Set<Long> exclude = new HashSet<>(interacted);
        if (seedId != null) exclude.add(seedId);
        Query filter = knnFilter(exclude, maxPrice, null);
        return knnRecall(m, es, qv, filter);
    }

    /**
     * UserCF 召回：相似用户画像的商品按「相似度 × 邻居内归一化得分」累加，再做全局归一化。
     * 与 CF 同约束：排除已交互/seed/下架/超价；无相似邻居返回空，该路自动关闭。
     */
    private Map<Long, Double> userCfRecall(RecommendModel m, String profileKey,
                                           Set<Long> interacted, Long seedId, BigDecimal maxPrice) {
        if (props.getUserCfWeight() <= 0) return Map.of();
        Map<String, Double> neighbors = m.userSimilar.get(profileKey);
        if (neighbors == null || neighbors.isEmpty()) return Map.of();
        Map<Long, Double> out = new HashMap<>();
        for (Map.Entry<String, Double> ne : neighbors.entrySet()) {
            Map<Long, Double> np = m.profileItem.get(ne.getKey());
            if (np == null || np.isEmpty()) continue;
            double max = 0.0;
            for (double v : np.values()) max = Math.max(max, v);
            if (max <= 0) continue;
            for (Map.Entry<Long, Double> ie : np.entrySet()) {
                Long candidate = ie.getKey();
                if (interacted.contains(candidate) || Objects.equals(candidate, seedId)
                        || !m.activeIds.contains(candidate) || priceAbove(m.spuById.get(candidate), maxPrice)) {
                    continue;
                }
                out.merge(candidate, ne.getValue() * (ie.getValue() / max), Double::sum);
            }
        }
        normalize(out);
        return out;
    }

    /** kNN 召回：返回 id → 相似度（(1+cos)/2，截断到 [0,1]），ES 异常时返回空并降级。 */
    private Map<Long, Double> knnRecall(RecommendModel m, ElasticsearchClient es,
                                        float[] queryVec, Query filter) {
        try {
            List<Float> qv = new ArrayList<>(queryVec.length);
            for (float v : queryVec) qv.add(v);
            int topK = Math.max(1, props.getVectorRecallTopK());
            int numCandidates = Math.max(topK, props.getVectorNumCandidates());
            SearchResponse<Void> resp = es.search(s -> s
                            .index(indexPrefix + "_spu")
                            .knn(k -> k.field("nameVec").queryVector(qv)
                                    .k((long) topK)
                                    .numCandidates((long) numCandidates)
                                    .filter(List.of(filter)))
                            .size(topK),
                    Void.class);
            Map<Long, Double> out = new HashMap<>();
            for (Hit<Void> hit : resp.hits().hits()) {
                if (hit.id() == null || hit.score() == null) continue;
                double score = hit.score();
                if (score < props.getVectorMinScore()) continue;
                long id;
                try {
                    id = Long.parseLong(hit.id());
                } catch (NumberFormatException ex) {
                    continue;
                }
                if (!m.activeIds.contains(id)) continue;
                out.put(id, Math.min(1.0, score));
            }
            return out;
        } catch (Exception ex) {
            log.warn("[recommend] vector kNN recall failed: {}", ex.getMessage());
            return Map.of();
        }
    }

    private static Query knnFilter(Set<Long> excludeIds, BigDecimal maxPrice, Long categoryId) {
        return Query.of(q -> q.bool(b -> {
            b.filter(f -> f.term(t -> t.field("status").value(1L)));
            if (categoryId != null) {
                b.filter(f -> f.term(t -> t.field("categoryId").value(categoryId)));
            }
            if (maxPrice != null) {
                b.filter(f -> f.range(r -> r.field("minPrice").lte(JsonData.of(maxPrice))));
            }
            if (excludeIds != null && !excludeIds.isEmpty()) {
                List<String> ids = excludeIds.stream().map(String::valueOf).collect(Collectors.toList());
                b.mustNot(f -> f.ids(i -> i.values(ids)));
            }
            return b;
        }));
    }

    // ===================== 工具 =====================

    private static boolean priceAbove(Spu spu, BigDecimal maxPrice) {
        return spu != null && maxPrice != null && spu.getMinPrice() != null
                && spu.getMinPrice().compareTo(maxPrice) > 0;
    }

    private double seedMultiplier(Spu seed, Spu candidate) {
        if (seed == null || candidate == null) return 1.0;
        double catBoost = Objects.equals(seed.getCategoryId(), candidate.getCategoryId()) ? 1.0 : 0.0;
        double seedPrice = seed.getMinPrice() == null ? 0.0 : seed.getMinPrice().doubleValue();
        double priceBoost = priceAffinity(candidate.getMinPrice(), seedPrice);
        return 1.0 + props.getSeedCategoryBoost() * catBoost + props.getSeedPriceBoost() * priceBoost;
    }

    private double fatigueFactor(double fatigue) {
        double penalty = Math.min(props.getExposureNegativeMaxPenalty(),
                props.getExposureNegativeWeight() * fatigue);
        return Math.max(0.0, 1.0 - penalty);
    }
}