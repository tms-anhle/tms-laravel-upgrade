<?php
// Rector cho bước L12 → L13. Dùng bộ "without-attributes": KHÔNG chuyển $fillable/$hidden sang
// attribute #[Fillable] (chỉ là làm đẹp code) — nguyên tắc thay đổi tối thiểu khi nâng cấp.
use Rector\Config\RectorConfig;

return RectorConfig::configure()
    ->withPaths(['/app/app', '/app/config', '/app/database', '/app/routes', '/app/tests'])
    ->withAutoloadPaths(['/app/vendor/autoload.php'])
    ->withSets([__DIR__ . '/vendor/driftingly/rector-laravel/config/sets/laravel130-without-attributes.php']);
