# 模型库扩充清单（A 阶段草案）

> 目标：从 30 个扩到尽可能多，先定骨架再补细节
> 筛选标准：**必须能转成可计算的方程**；纯定性知识点不纳入模型库

---

## 一、现有 30 个的分布（问题很直观）

| 学段 | 现有 | 教材章节数 | 缺口 |
|---|---|---|---|
| 八年级 | **10** | 12 章 | 光、声、力、液体压强、浮沉条件基本空白 |
| 九年级 | **5** | 10 章 | 缺焦耳定律、电功、热机效率 |
| 高一 | **8** | 8 章 | 缺力的合成、斜抛、万有引力、向心力 |
| 高二 | **6** | 8 章 | 缺安培力、动量定理、变压器、电容 |
| 高三 | **1** | 4 章 | 几乎空白（气体、光电效应、核物理全缺） |

---

## 二、新增清单（按教材章节）

标注：✅ 纯计算｜⚠️ 半定量（需先做定性判断再算）｜❌ 纯定性（**不纳入**）

### 八年级（12 章）

| 章节 | 模型 | 公式 | 判定 |
|---|---|---|---|
| 机械运动 | `avg-speed` 平均速度 | v = s总 / t总 | ✅ |
| 机械运动 | `relative-motion` 相对运动 | — | ❌ |
| 声现象 | `sound-speed` 声速 | s = v·t | ✅ |
| 声现象 | `echo` 回声测距 | s = v·t/2 | ✅ |
| 物态变化 | `heat-absorption` 吸放热 | Q = cmΔt（与现有 heat-q-cmdt 重复） | 跳过 |
| 光现象 | `mirror-image` 平面镜成像 | 像距 = 物距 | ✅ |
| 光现象 | `light-reflection` 光的反射 | 反射角 = 入射角 | ✅ |
| 光现象 | `light-refraction` 光的折射 | — | ❌ |
| 透镜 | `lens-imaging` 凸透镜成像 | 初中只要求定性 | ❌ |
| 质量密度 | （已有 density，补应用类） | — | 跳过 |
| 力 | `gravity` 重力 | G = m·g | ✅ |
| 力 | `friction` 摩擦力 | 匀速时 f = F拉 | ⚠️ |
| 运动和力 | `two-force-balance` 二力平衡 | 合力 = 0 | ⚠️ |
| 压强 | `liquid-pressure` 液体压强 | p = ρgh | ✅ |
| 压强 | `atmospheric-pressure` 大气压 | — | ❌ |
| 浮力 | `floating-condition` 浮沉条件 | F浮 与 G 比较 | ⚠️ |
| 浮力 | `buoyancy-float` 漂浮 | F浮 = G | ✅ |
| 功和机械能 | `power-fv` 功率变式 | P = F·v | ✅ |
| 功和机械能 | `work-principle` 功的原理 | F·L = G·h | ✅ |
| 简单机械 | （已有 lever/pulley/inclined-plane） | — | 跳过 |

**八年级新增：12 个**（✅ 9 个 + ⚠️ 3 个）

### 九年级（10 章）

| 章节 | 模型 | 公式 | 判定 |
|---|---|---|---|
| 内能 | （已有 heat-q-cmdt / specific-heat） | — | 跳过 |
| 内能的利用 | `heat-engine-efficiency` 热机效率 | η = W有用 / Q放 | ✅ |
| 电流和电路 | `current-rules` 电流规律 | 串联 I=I1=I2；并联 I=I1+I2 | ✅ |
| 电压电阻 | `voltage-rules` 电压规律 | 并联 U=U1=U2；串联 U=U1+U2 | ✅ |
| 电压电阻 | `resistance-factors` 电阻影响因素 | — | ❌ |
| 欧姆定律 | `volt-ampere` 伏安法测电阻 | R = U/I | ✅ |
| 电功率 | `joule-law` 焦耳定律 | Q = I²Rt | ✅ |
| 电功率 | `electric-work` 电功 | W = UIt | ✅ |
| 电功率 | `rated-power` 额定功率 | P额 = U额·I额 | ✅ |
| 电与磁 | `magnetic-field` 磁场方向 | — | ❌ |
| 电与磁 | `electromagnet` 电磁铁 | — | ❌ |
| 电与磁 | `motor-generator` 电动机/发电机原理 | — | ❌ |
| 信息的传递 | `wave-speed-em` 电磁波速 | c = λf | ✅ |

**九年级新增：8 个**（✅ 8 个）

### 高一（8 章）

| 章节 | 模型 | 公式 | 判定 |
|---|---|---|---|
| 运动描述 | （已有 uniform-acceleration / free-fall） | — | 跳过 |
| 相互作用 | `force-composition` 力的合成 | F = √(F1²+F2²+2F1F2cosθ) | ✅ |
| 相互作用 | `force-decomposition` 力的分解 | 正交分解 Fx=Fcosθ | ✅ |
| 相互作用 | `newton-third` 牛顿第三定律 | — | ❌ |
| 牛顿定律 | `weightlessness` 超重失重 | N = m(g±a) | ✅ |
| 抛体运动 | `oblique-projectile` 斜抛 | x=v₀cosθ·t，y=v₀sinθ·t-½gt² | ✅ |
| 圆周运动 | `centripetal-force` 向心力 | F = mv²/r | ✅ |
| 圆周运动 | `vertical-circle` 竖直圆轨道临界 | mg = mv²/R | ✅ |
| 万有引力 | `universal-gravitation` 万有引力 | F = GMm/r² | ✅ |
| 万有引力 | `satellite-motion` 卫星运动 | GMm/r² = mv²/r | ✅ |
| 机械能 | （已有 mech-energy / work-energy-theorem） | — | 跳过 |

**高一新增：8 个**（✅ 8 个）

### 高二（8 章）

| 章节 | 模型 | 公式 | 判定 |
|---|---|---|---|
| 静电场 | `electric-field` 场强 | E = F/q | ✅ |
| 静电场 | `capacitor` 电容 | C = Q/U | ✅ |
| 电路 | `series-parallel-high` 高中电路 | 闭合电路+串并联组合 | ✅ |
| 磁场 | `ampere-force` 安培力 | F = BIL | ✅ |
| 动量 | `impulse-momentum` 动量定理 | Ft = Δp | ✅ |
| 动量 | `elastic-collision` 弹性碰撞 | 动量守恒+动能守恒 | ✅ |
| 机械振动 | `pendulum` 单摆 | T = 2π√(L/g) | ✅ |
| 机械波 | `wave-speed` 波速 | v = λf | ✅ |
| 机械波 | `wave-interference` 干涉 | — | ❌ |
| 光 | `refraction-law` 折射定律 | n = sinθ1/sinθ2 | ✅ |
| 光 | `total-reflection` 全反射临界角 | sinC = 1/n | ✅ |
| 电磁感应 | `lenz-law` 楞次定律 | — | ❌ |
| 交变电流 | `transformer` 变压器 | U1/U2 = n1/n2 | ✅ |
| 交变电流 | `ac-effective` 交流有效值 | U有效 = Umax/√2 | ✅ |

**高二新增：12 个**（✅ 12 个）

### 高三（4 章）

| 章节 | 模型 | 公式 | 判定 |
|---|---|---|---|
| 热力学 | `gas-law` 气体实验定律 | PV/T = C | ✅ |
| 热力学 | `ideal-gas` 理想气体方程 | PV = nRT | ✅ |
| 原子物理 | `photoelectric-effect` 光电效应 | Ek = hν - W | ✅ |
| 原子物理 | `bohr-model` 玻尔能级 | En = E1/n² | ✅ |
| 原子核 | `nuclear-decay` 核衰变 | 半衰期 N = N₀(1/2)^(t/T) | ✅ |
| 原子核 | `mass-energy` 质能方程 | E = mc² | ✅ |
| 波粒二象性 | `de-broglie` 德布罗意波 | λ = h/p | ✅ |
| 光学 | `double-slit` 双缝干涉 | Δx = Lλ/d | ✅ |

**高三新增：8 个**（✅ 8 个）

---

## 三、合计

| 学段 | 现有 | 新增 | 合计 |
|---|---|---|---|
| 八年级 | 10 | 12 | 22 |
| 九年级 | 5 | 8 | 13 |
| 高一 | 8 | 8 | 16 |
| 高二 | 6 | 12 | 18 |
| 高三 | 1 | 8 | 9 |
| **总计** | **30** | **48** | **78** |

### 被排除的（纯定性，14 个）

相对运动、光的折射、凸透镜成像、大气压、电阻影响因素、磁场方向、电磁铁、电动机/发电机原理、牛顿第三定律、楞次定律、自感、干涉、多普勒效应等。

**它们不是没用，而是没有可计算的方程**，放进模型库也无法参与求解。

---

## 四、关于"120 个"这个目标

按教材能挖出的**可计算模型约 78 个**。要凑到 120，只有三条路：

| 做法 | 效果 | 代价 |
|---|---|---|
| **A. 拆分变形公式**（s=vt、t=s/v 各算一个） | 数量翻倍 | 模型库虚胖，一个公式占 3 个 ID |
| **B. 加"实验类"模型**（伏安法、测密度、测浮力） | +10~15 | 有公式但更偏操作流程 |
| **C. 接受 78~85** | 诚实 | 数量不达 120 |

**我的建议是 C + 少量 B**：
- 78 个纯计算模型已经覆盖初高中所有主干公式
- 再补 10 个左右"实验类"（如"伏安法测电阻"、"用天平和量筒测密度"）到 **88 个**
- **不建议 A**——拆分变形公式会让模型库变成"一个公式三个 ID"的数字游戏，评估时会互相抢匹配

---

## 五、下一步

确认清单后，我按这个顺序落地：

1. **补齐 48 个新模型的完整字段**（condition / equations / variables / prerequisites / not_applicable / trigger / exclude）
2. **按 78 个模型出 90 题评估集**（每模型至少 1 题，重点模型 2~3 题）
3. **跑评估，按 `no_formula` 缺口再补**

请确认：
- 接受 **78 个**（加少量实验类到 88），还是坚持 120？
- 清单里有漏掉的重要模型吗？
