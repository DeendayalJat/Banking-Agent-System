-- Run once as a MySQL admin:  mysql -u root -p < sql/create_user.sql
-- Then put the same user/password in .env (MYSQL_USER / MYSQL_PASSWORD).
CREATE DATABASE IF NOT EXISTS banking_db CHARACTER SET utf8mb4;
CREATE USER IF NOT EXISTS 'banking_user'@'localhost' IDENTIFIED BY 'ChangeThisPassword1';
CREATE USER IF NOT EXISTS 'banking_user'@'127.0.0.1' IDENTIFIED BY 'ChangeThisPassword1';
GRANT ALL PRIVILEGES ON banking_db.* TO 'banking_user'@'localhost';
GRANT ALL PRIVILEGES ON banking_db.* TO 'banking_user'@'127.0.0.1';
FLUSH PRIVILEGES;
