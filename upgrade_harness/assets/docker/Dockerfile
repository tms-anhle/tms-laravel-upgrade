# Image PHP dùng chung cho mọi bước nâng cấp: build với --build-arg PHP_VERSION=7.2|7.3|7.4|8.0|...|8.5
ARG PHP_VERSION=8.0
FROM php:${PHP_VERSION}-cli

COPY --from=mlocati/php-extension-installer:2 /usr/bin/install-php-extensions /usr/local/bin/
RUN install-php-extensions pdo_mysql zip intl bcmath gd pcntl @composer

ENV COMPOSER_ALLOW_SUPERUSER=1 COMPOSER_NO_INTERACTION=1
WORKDIR /app
