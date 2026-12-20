package com.stellar.service.impl;

import com.stellar.entity.Spu;

import java.math.BigDecimal;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** 推荐模块纯函数工具：画像键、价格亲和、归一化、曝光/搜索词解析。 */
final class RecommendSupport {

    static final String USER_PREFIX = "u:";
    static final String DEVICE_PREFIX = "d:";

    /** 曝光商品列表：兼容推荐位的 itemIds 与首页模块的 spuIds 两种埋点格式 */
    private static final Pattern EXPOSURE_IDS = Pattern.compile("\"(?:itemIds|spuIds)\"\\s*:\\s*\\[([^\\]]*)]");
    /** 单条曝光最多解析的商品数，防止异常 extra 撑爆内存 */
    private static final int EXPOSURE_MAX_ITEMS = 60;
    /** 由停用字组成的 bigram 不参与匹配（“用的”“给的”这类无信息片段） */
    private static final Set<Character> KEYWORD_STOP_CHARS = Set.of(
            '的', '了', '用', '给', '想', '要', '买', '个', '台', '款', '我', '你', '他', '她',
            '是', '和', '与', '有', '没', '吗', '呢', '啊', '把', '被', '在', '就', '还', '也',
            '都', '这', '那', '哪', '怎', '么', '样', '些', '帮', '找', '下', '一', '能', '可');

    private RecommendSupport() {
    }

    static String profileKey(Long userId, String deviceId) {
        if (userId != null) return USER_PREFIX + userId;
        if (deviceId != null && !deviceId.isBlank()) return DEVICE_PREFIX + deviceId;
        return null;
    }

    static boolean priceAbove(Spu spu, BigDecimal maxPrice) {
        return spu != null && maxPrice != null && spu.getMinPrice() != null
                && spu.getMinPrice().compareTo(maxPrice) > 0;
    }

    static double priceAffinity(BigDecimal price, double avgPrice) {
        if (price == null) return 0.5;
        if (avgPrice <= 0) return 0.5;
        double p = price.doubleValue();
        double ratio = Math.abs(p - avgPrice) / Math.max(avgPrice, 100.0);
        return Math.max(0.0, 1.0 - ratio);
    }

    static void normalize(Map<Long, Double> scores) {
        double max = 0.0;
        for (double v : scores.values()) max = Math.max(max, v);
        if (max <= 0) return;
        final double maxValue = max;
        scores.replaceAll((k, v) -> v / maxValue);
    }

    static double eventWeight(String eventType) {
        if (eventType == null) return 0.0;
        return switch (eventType) {
            case "view_item" -> 1.0;
            case "add_to_cart" -> 3.0;
            case "favorite" -> 4.0;
            case "order_placed" -> 5.0;
            default -> 0.0;
        };
    }

    /** 从 extra 里提取曝光商品 ID：兼容 {"itemIds":[...]} 与 {"spuIds":[...]} */
    static List<Long> parseExposureSpuIds(String extra) {
        if (extra == null || extra.isEmpty()) return List.of();
        Matcher matcher = EXPOSURE_IDS.matcher(extra);
        if (!matcher.find()) return List.of();
        List<Long> ids = new ArrayList<>();
        for (String token : matcher.group(1).split(",")) {
            String s = token.trim();
            if (s.isEmpty()) continue;
            try {
                ids.add(Long.parseLong(s));
            } catch (NumberFormatException e) {
                // extra 被截断时尾部可能是半个数字，保留已解析部分
                return ids;
            }
            if (ids.size() >= EXPOSURE_MAX_ITEMS) break;
        }
        return ids;
    }

    /** 曝光场景强度：推荐位是“给他看但没点”，普通列表更可能是没滑到 */
    static double exposureSceneWeight(String scene) {
        if (scene == null) return 0.5;
        if (scene.startsWith("recommend")) return 1.0;
        return switch (scene) {
            case "home", "category", "list", "search", "favorites" -> 0.5;
            default -> 0.0;
        };
    }

    /** 只保留汉字/字母/数字并转小写，抹平空格、引号、标点带来的同词不同串 */
    static String normalizeText(String raw) {
        if (raw == null) return "";
        StringBuilder sb = new StringBuilder(raw.length());
        for (int i = 0; i < raw.length(); i++) {
            char c = Character.toLowerCase(raw.charAt(i));
            if (Character.isLetterOrDigit(c)) sb.append(c);
        }
        return sb.toString();
    }

    /**
     * 可检索文本 = 商品名称 + 副标题 + 类目名。
     * 描述文本不参与：里面“游戏/电脑/手机”这类泛词会把关键词意图扩散到无关类目。
     * 类目名参与是为了覆盖品类词（“智能穿戴”“生活家电”），这类词在商品标题里往往不出现。
     */
    static String buildSearchText(Spu s) {
        String name = s.getName() == null ? "" : s.getName();
        String subTitle = s.getSubTitle() == null ? "" : s.getSubTitle();
        String category = s.getCategoryName() == null ? "" : s.getCategoryName();
        return normalizeText(name + " " + subTitle + " " + category);
    }

    /** 关键词与商品文本的匹配分：整词包含记 1.0，否则按有效 bigram 覆盖率（0~1） */
    static double keywordScore(String kw, String text) {
        if (text.isEmpty()) return 0.0;
        if (text.contains(kw)) return 1.0;
        List<String> grams = keywordBigrams(kw);
        if (grams.isEmpty()) return 0.0;
        int hit = 0;
        for (String g : grams) {
            if (text.contains(g)) hit++;
        }
        return (double) hit / grams.size();
    }

    /** 中文无空格分词，用 2-gram 近似；含停用字的组合直接丢弃（“用的”“给的”） */
    private static List<String> keywordBigrams(String kw) {
        List<String> out = new ArrayList<>();
        Set<String> seen = new HashSet<>();
        for (int i = 0; i + 1 < kw.length(); i++) {
            char a = kw.charAt(i);
            char b = kw.charAt(i + 1);
            if (KEYWORD_STOP_CHARS.contains(a) || KEYWORD_STOP_CHARS.contains(b)) continue;
            String gram = kw.substring(i, i + 2);
            if (seen.add(gram)) out.add(gram);
        }
        return out;
    }
}
