CREATE TABLE repair_patches (
    draw_code text NOT NULL REFERENCES draw_sessions(code),
    patch_ref text NOT NULL,
    from_cm integer NOT NULL,
    to_cm integer NOT NULL,
    left_cm integer NOT NULL,
    right_cm integer NOT NULL,
    sweep_log text NOT NULL,
    current_round integer NOT NULL DEFAULT 1 CHECK (current_round > 0),
    accepted_by text REFERENCES users(username),
    PRIMARY KEY (draw_code,patch_ref),
    CHECK (to_cm > from_cm AND right_cm-left_cm >= 2)
);

CREATE TABLE sweep_retests (
    draw_code text NOT NULL,
    patch_ref text NOT NULL,
    round_number integer NOT NULL CHECK (round_number >= 2),
    repair_log text NOT NULL,
    authorized_by text NOT NULL REFERENCES users(username),
    PRIMARY KEY (draw_code,patch_ref,round_number),
    FOREIGN KEY (draw_code,patch_ref) REFERENCES repair_patches(draw_code,patch_ref)
);
