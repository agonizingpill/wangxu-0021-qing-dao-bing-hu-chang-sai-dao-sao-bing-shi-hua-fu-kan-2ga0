CREATE TABLE sheets (
    code text PRIMARY KEY,
    length_cm integer NOT NULL CHECK (length_cm BETWEEN 1500 AND 7000),
    width_cm integer NOT NULL CHECK (width_cm BETWEEN 200 AND 700)
);

CREATE TABLE draw_sessions (
    code text PRIMARY KEY,
    sheet text NOT NULL REFERENCES sheets(code),
    stone_set text NOT NULL,
    starts_at timestamptz NOT NULL,
    phase text NOT NULL DEFAULT 'ice_check' CHECK (phase IN ('ice_check','certified')),
    UNIQUE (sheet, starts_at)
);
