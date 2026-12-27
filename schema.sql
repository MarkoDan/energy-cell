CREATE TABLE IF NOT EXISTS apartments (
    id INT AUTO_INCREMENT PRIMARY KEY,
    code VARCHAR(10) NOT NULL UNIQUE,
    entrance TINYINT NOT NULL,
    floor TINYINT NOT NULL,
    letter CHAR(1) NOT NULL
);

CREATE TABLE IF NOT EXISTS users (
    id INT AUTO_INCREMENT PRIMARY KEY,
    apartment_id INT NULL UNIQUE,
    full_name VARCHAR(100) NOT NULL,
    email VARCHAR(150) NOT NULL UNIQUE,
    pin_hash CHAR(64) NOT NULL,
    pin_salt CHAR(32) NOT NULL,
    password_hash VARCHAR(255) NULL,
    role VARCHAR(20) NOT NULL DEFAULT 'resident',
    failed_attempts TINYINT NOT NULL DEFAULT 0,
    locked_until DATETIME NULL,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (apartment_id) REFERENCES apartments(id)
);

CREATE TABLE IF NOT EXISTS accounts (
    id INT AUTO_INCREMENT PRIMARY KEY,
    apartment_id INT NOT NULL UNIQUE,
    balance_liters DECIMAL(8,2) NOT NULL DEFAULT 0.00,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    FOREIGN KEY (apartment_id) REFERENCES apartments(id)
);

-- INSERT INTO apartments (code, entrance, floor, letter) VALUES ('270405C', 4, 5, 'C');
-- INSERT INTO accounts (apartment_id, balance_liters) VALUES (1, 25.00);


CREATE TABLE IF NOT EXISTS transactions (
    id INT AUTO_INCREMENT PRIMARY KEY,
    apartment_id INT NOT NULL,
    user_id INT NULL,
    tap_session_id INT NULL,
    type ENUM('DEPOSIT','TAP','ADJUSTMENT') NOT NULL,
    amount_liters DECIMAL(8,2) NOT NULL,
    balance_after DECIMAL(8,2) NOT NULL,
    stripe_session_id VARCHAR(100) NULL,
    note VARCHAR(255) NULL,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (apartment_id) REFERENCES apartments(id),
    FOREIGN KEY (user_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS nodes (
    id INT AUTO_INCREMENT PRIMARY KEY,
    node_key VARCHAR(32) NOT NULL UNIQUE,
    location VARCHAR(100) NOT NULL,
    node_type ENUM('floor_tap','stander') NOT NULL,
    last_seen DATETIME NULL
);

CREATE TABLE IF NOT EXISTS tap_sessions (
    id INT AUTO_INCREMENT PRIMARY KEY,
    node_id INT NOT NULL,
    user_id INT NOT NULL,
    apartment_id INT NOT NULL,
    requested_liters DECIMAL(6,2) NOT NULL,
    delivered_liters DECIMAL(6,2) NOT NULL DEFAULT 0.00,
    status ENUM('REQUESTED','ACTIVE','DONE','ABORTED','ERROR_LOCKED') NOT NULL DEFAULT 'REQUESTED',
    started_at DATETIME NULL,
    last_pulse_at DATETIME NULL,
    ended_at DATETIME NULL,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (node_id) REFERENCES nodes(id),
    FOREIGN KEY (user_id) REFERENCES users(id),
    FOREIGN KEY (apartment_id) REFERENCES apartments(id)
);


CREATE TABLE deposit_events (
    id INT AUTO_INCREMENT PRIMARY KEY,
    stripe_event_id VARCHAR(100) UNIQUE NOT NULL,
    apartment_id INT NOT NULL,
    amount_dkk DECIMAL(10,2) NOT NULL,
    liters DECIMAL(10,2) NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);


CREATE TABLE config (
    cfg_key   VARCHAR(50) PRIMARY KEY,
    cfg_value VARCHAR(200) NOT NULL,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        ON UPDATE CURRENT_TIMESTAMP
);