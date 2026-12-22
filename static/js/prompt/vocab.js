// Quick choices for the look cards. The values go to the model, so they are Simplified Chinese;
// the page shows them through s2t. `many` = several values joined with "、".
export const PERSON = [
  { key: "who", many: false, list: ["年轻女性", "年轻男性", "中年女性", "中年男性", "老奶奶", "老爷爷", "小女孩", "小男孩", "动物角色", "机器人"] },
  { key: "hair", many: true, list: ["及腰长发", "齐肩发", "短发", "大波浪", "微卷", "直发", "空气刘海", "中分", "马尾", "麻花辫", "盘发", "平头", "狼尾"] },
  { key: "hairColor", many: false, list: ["乌黑", "棕黑色", "栗棕色", "亚麻色", "金黄色", "银灰色", "酒红色", "粉紫色", "雾蓝色", "花白"] },
  { key: "top", many: true, list: ["素色T恤", "白衬衫", "高领毛衣", "针织衫", "连帽衫", "西装", "牛仔外套", "皮衣", "风衣", "羽绒服", "旗袍", "汉服", "礼服裙", "运动背心", "校服"] },
  { key: "bottom", many: false, list: ["直筒牛仔裤", "阔腿裤", "西装裤", "运动裤", "短裤", "短裙", "过膝长裙", "百褶裙", "皮裤"] },
  { key: "acc", many: true, list: ["细框眼镜", "墨镜", "棒球帽", "贝雷帽", "耳环", "项链", "手表", "围巾", "领带", "发带", "背包", "手套"] },
  { key: "other", many: true, list: ["白皙皮肤", "小麦色皮肤", "淡妆", "浓妆", "胡须", "雀斑", "身形修长", "体格健壮", "白色球鞋", "长靴", "皮鞋", "赤脚"] },
];
export const PLACE = [
  { key: "place", many: false, list: ["家中客厅", "卧室", "厨房", "办公室", "教室", "咖啡店", "餐厅", "商场", "地铁站", "城市街头", "天台", "公园草地", "海滩", "山顶", "树林", "雪地", "古镇", "摄影棚", "舞台"] },
  { key: "time", many: false, list: ["日出时分", "上午", "正午", "傍晚", "夜里", "深夜"] },
  { key: "weather", many: false, list: ["晴朗", "多云", "小雨", "大雨", "飘雪", "薄雾", "大风"] },
  { key: "light", many: true, list: ["自然光", "窗边柔光", "侧逆光", "金色夕阳", "暖色台灯", "冷白灯", "霓虹灯光", "烛光", "聚光灯", "硬光大反差"] },
  { key: "mood", many: true, list: ["温暖", "清新", "宁静", "热闹", "浪漫", "神秘", "紧张", "忧郁", "怀旧", "科幻", "电影感"] },
  { key: "envOther", many: true, list: ["木质地板", "白色墙面", "整面落地窗", "绿色植物", "积水倒影", "飘落的花瓣", "远处的人群", "来往车辆", "浅景深背景"] },
];
export const PERSON_KEYS = PERSON.map((f) => f.key);
export const PLACE_KEYS = PLACE.map((f) => f.key);
export const LANGS = ["Chinese", "English", "Japanese", "Korean"];
