-- 050: 取证规则版本、场务上报底账与交叠边界复勘
--
-- 场景规则（更新后的取证规则 R2）：
--   1. 证据绑定到采证时的补丁边界版本；
--   2. 两笔以上上报描述同一段冰时，必须先复勘合并为唯一在册冰面，
--      交叠范围只保留一套证据（由最终在册补丁承载）；
--   3. 规则更新后，被新边界取代的旧边界上的通过一律失效；
--   4. 边界未动的补丁继续使用原证据（按新规则追认）。

CREATE TABLE evidence_rules (
    rule_version text PRIMARY KEY
        CHECK (rule_version ~ '^R[0-9]{1,3}(-[A-Z0-9-]{1,20})?$'),
    title text NOT NULL,
    policy text NOT NULL DEFAULT '',
    effective_at timestamptz NOT NULL DEFAULT now(),
    created_by text REFERENCES users(username)
);

-- 迁移前既有 DTW/左右半道取证流程所适用的首轮规则。
INSERT INTO evidence_rules(rule_version, title, policy, created_by)
VALUES (
    'R1',
    '首轮试滑取证规则',
    '同赛道同壶组至少四条尺寸相近洁净参考；DTW 相位限制 ±3 采样；'
        || '速度差尺度 0.30 m/s、每采样下降量尺度 0.12 m/s；'
        || '判准为参考间留一最近邻距离中位数乘 2.8 并设 0.24 下限。',
    NULL
)
ON CONFLICT (rule_version) DO NOTHING;

ALTER TABLE draw_sessions ADD COLUMN IF NOT EXISTS active_rule text NOT NULL DEFAULT 'R1'
    REFERENCES evidence_rules(rule_version);

-- 补丁在册状态：active 计入开赛卡；superseded 表示边界已被复勘合并取代；
-- withdrawn 表示上报/补丁被撤回。后两者的证据不得用于开赛认证。
ALTER TABLE repair_patches ADD COLUMN IF NOT EXISTS status text NOT NULL DEFAULT 'active'
    CHECK (status IN ('active', 'superseded', 'withdrawn'));
ALTER TABLE repair_patches ADD COLUMN IF NOT EXISTS boundary_revision integer NOT NULL DEFAULT 1
    CHECK (boundary_revision > 0);
ALTER TABLE repair_patches ADD COLUMN IF NOT EXISTS evidence_rule text
    REFERENCES evidence_rules(rule_version);
ALTER TABLE repair_patches ADD COLUMN IF NOT EXISTS superseded_by text;
ALTER TABLE repair_patches
    ADD CONSTRAINT repair_patches_superseded_by_fk
    FOREIGN KEY (draw_code, superseded_by)
    REFERENCES repair_patches(draw_code, patch_ref);

-- 两名场务的原始上报（仅登记主张，不做重叠拒绝；重叠在复勘环节裁决）。
CREATE TABLE patch_reports (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    draw_code text NOT NULL REFERENCES draw_sessions(code),
    report_ref text NOT NULL,
    reporter text NOT NULL REFERENCES users(username),
    from_cm integer NOT NULL CHECK (from_cm >= 0),
    to_cm integer NOT NULL CHECK (to_cm <= 7000),
    left_cm integer NOT NULL CHECK (left_cm >= 0),
    right_cm integer NOT NULL CHECK (right_cm <= 7000),
    sweep_log text NOT NULL,
    submitted_at timestamptz NOT NULL DEFAULT now(),
    status text NOT NULL DEFAULT 'received'
        CHECK (status IN ('received', 'merged', 'trimmed', 'rejected')),
    resolution text,
    UNIQUE (draw_code, report_ref),
    CHECK (to_cm > from_cm AND right_cm - left_cm >= 2)
);

-- 每次复勘合并的裁决记录：上报清单、合并几何、交叠台账与失效证据。
CREATE TABLE patch_reconciliations (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    draw_code text NOT NULL REFERENCES draw_sessions(code),
    merged_patch_ref text NOT NULL,
    rule_version text NOT NULL REFERENCES evidence_rules(rule_version),
    report_refs jsonb NOT NULL,
    geometry jsonb NOT NULL,
    overlap_map jsonb NOT NULL,
    invalidated_tags jsonb NOT NULL DEFAULT '[]',
    created_by text NOT NULL REFERENCES users(username),
    created_at timestamptz NOT NULL DEFAULT now()
);

-- 试滑采集时所对应的补丁边界版本。
ALTER TABLE clearance_throws ADD COLUMN IF NOT EXISTS boundary_revision integer NOT NULL DEFAULT 1;

-- 每条比对证据在当前取证规则下的效力。比对通过（throw_comparisons.passed）
-- 与证据效力（valid）是两件事：旧边界上即使 passed=true 也可被裁定 invalid。
CREATE TABLE evidence_validity (
    throw_tag text PRIMARY KEY REFERENCES clearance_throws(tag) ON DELETE CASCADE,
    rule_version text NOT NULL REFERENCES evidence_rules(rule_version),
    valid boolean NOT NULL,
    status text NOT NULL CHECK (status IN ('valid', 'invalidated')),
    reason text,
    decided_at timestamptz NOT NULL DEFAULT now(),
    decided_by text REFERENCES users(username)
);

CREATE INDEX IF NOT EXISTS idx_evidence_validity_status ON evidence_validity(status);
CREATE INDEX IF NOT EXISTS idx_patch_reports_draw_status ON patch_reports(draw_code, status);
CREATE INDEX IF NOT EXISTS idx_repair_patches_draw_status ON repair_patches(draw_code, status);
