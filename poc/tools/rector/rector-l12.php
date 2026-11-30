<?php
// Rector cho bước nhảy L8 → L12: áp dụng gộp các bộ quy tắc nâng cấp L9..L12
use Rector\Config\RectorConfig;
use RectorLaravel\Set\LaravelSetList;

return RectorConfig::configure()
    ->withPaths(['/app/app', '/app/config', '/app/database', '/app/routes', '/app/tests'])
    ->withAutoloadPaths(['/app/vendor/autoload.php'])
    ->withSets([
        LaravelSetList::LARAVEL_90,
        LaravelSetList::LARAVEL_100,
        LaravelSetList::LARAVEL_110,
        LaravelSetList::LARAVEL_120,
    ]);
