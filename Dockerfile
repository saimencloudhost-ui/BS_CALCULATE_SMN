FROM php:8.2-apache

RUN a2enmod rewrite \
    && docker-php-ext-install mysqli pdo pdo_mysql

# Instal Python 3 dan pip
RUN apt-get update && apt-get install -y python3 python3-pip \
    && rm -rf /var/lib/apt/lists/*

COPY . /var/www/html/

# Instal library Python jika file requirements.txt tersedia
RUN if [ -f /var/www/html/requirements.txt ]; then \
        pip3 install --no-cache-dir --break-system-packages -r /var/www/html/requirements.txt; \
    fi

RUN chown -R www-data:www-data /var/www/html \
    && chmod -R 755 /var/www/html

EXPOSE 80