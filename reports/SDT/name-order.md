# 山东电信频道命名与排序对齐

以移动HTTP主清单的真实显示名和相对顺序为准，RTSP仅补充HTTP缺少的规范名。
语义键复用移动组播生成器的别名表；4K与高清保持独立。

完整输入为 external/SDT-Source/maintained/ 下三份维护版存档。
按原记录多重集校验，保留URL、logo、resolution、原分组、回看和FCC等全部非名称字段；共享URL逐条保留。

| 模式 | 输入/输出条数 | 改名 | 位置改变 | 移动HTTP匹配 | 4K | 唯一URL |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| unicast | 258 | 52 | 227 | 255 | 10 | 258 |
| rtsp | 258 | 52 | 227 | 257 | 11 | 238 |
| multicast | 265 | 52 | 234 | 262 | 16 | 265 |

改名与位置改变均相对维护输入存档逐条统计。

当前移动两主表缺少以下频道，保留电信原显示名：山东海洋频道、济宁高新区。日后参考出现同义频道时再取其真实显示名。

每种模式生成16地市，共48份；城市版继承主表顺序与参数，仅按原有 city_group 规则替换 group-title。
市级频道保持原组，本市县级归山东频道，其他城市县级归县级频道。临淄归淄博、龙口归烟台、莱钢归济南。

电信独有台按原分组及地市靠相应类别插入；独有卫视4K可邻近对应卫视，不影响共享频道的移动HTTP相对顺序。

HTTP主表保留原有HTTP/HLS与RTSP 4K备选混排；RTSP的共享地址维持输入现状。本次进行离线结构校验，播放连通性未测试。

```text
python scripts/align_sdt_with_mobile.py
python scripts/generate_sdt_telecom.py
python -m unittest scripts.test_align_sdt_with_mobile scripts.test_generate_sdt_telecom
```

首次建立存档使用 --capture-current；已有内容不同的存档会原样保留并报错。
后续手工维护先更新 maintained 存档，再运行默认入口；重复生成使用同一输入且结果确定。

逐条源位置、新位置和改名见 name-order.csv；输入与移动参考的SHA-256及验证结果见 name-order.json。
