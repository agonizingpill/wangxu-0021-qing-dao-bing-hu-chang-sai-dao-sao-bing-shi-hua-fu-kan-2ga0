CREATE TABLE draw_start_cards (
    draw_code text PRIMARY KEY REFERENCES draw_sessions(code),
    card_ref text NOT NULL UNIQUE,
    accepted_patches integer NOT NULL CHECK (accepted_patches > 0),
    certified_by text NOT NULL REFERENCES users(username)
);
