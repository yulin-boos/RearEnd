-- Existing MySQL installations only. Existing contact numbers have not been verified.
ALTER TABLE users
    ADD COLUMN login_phone CHAR(11) CHARACTER SET ascii COLLATE ascii_bin NULL,
    ADD UNIQUE KEY uq_users_login_phone (login_phone);
