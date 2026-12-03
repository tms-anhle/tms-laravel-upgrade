<?php

namespace Tests\Feature\Characterization;

// Template của tms-upgrade. Sửa các chỗ TODO(dự án); giữ nguyên cơ chế golden/ACCEPTED_DIFFS (harness dựa vào đó).
// Viết tương thích PHP 7.4 (bản gốc Laravel 6/7 có thể chạy PHP 7.x): không dùng str_contains, match, ?->, kiểu mixed.

use Carbon\Carbon;
use Illuminate\Foundation\Testing\DatabaseMigrations;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Hash;
use Tests\TestCase;

/**
 * Characterization test ("golden master"): ghi lại hành vi HIỆN TẠI của app (kể cả bug)
 * trên bản gốc, rồi sau mỗi bước nâng cấp so sánh lại. Khác biệt = hành vi đã thay đổi.
 *
 * - Lần đầu (hoặc UPDATE_GOLDEN=1): ghi file vào __golden__/
 * - Các lần sau: so sánh; nếu khác, ghi <tên>.actual.txt cạnh file golden và fail.
 *
 * Cố ý không dùng dataProvider/annotation/attribute để chạy được trên PHPUnit 9 → 12.
 */
abstract class CharacterizationTestCase extends TestCase
{
    // DatabaseMigrations (không dùng RefreshDatabase): MySQL không reset AUTO_INCREMENT khi rollback,
    // ID sẽ phụ thuộc thứ tự test → golden không ổn định.
    use DatabaseMigrations;

    /** Thời điểm cố định để created_at, "hết hạn", báo cáo... luôn ra cùng kết quả. */
    protected const FROZEN_NOW = '2026-01-15 10:00:00';

    /** TODO(dự án): bảng nghiệp vụ cần chụp trạng thái sau mỗi luồng ghi dữ liệu. */
    protected const SNAPSHOT_TABLES = [
        'users',
    ];

    /**
     * Khác biệt ĐÃ XEM XÉT và CHẤP NHẬN khi nâng cấp (không phải thay đổi hành vi nghiệp vụ).
     * Mỗi dòng: [regex, thay bằng] // lý do + bước nâng cấp. Danh sách này đưa vào báo cáo cho khách.
     */
    protected const ACCEPTED_DIFFS = [
    ];

    /** Áp ACCEPTED_DIFFS cho CẢ golden và actual lúc so sánh (golden gốc giữ nguyên, không ghi lại). */
    protected function applyAcceptedDiffs(string $s): string
    {
        foreach (self::ACCEPTED_DIFFS as [$pattern, $replacement]) {
            $s = preg_replace($pattern, $replacement, $s);
        }
        return $s;
    }

    protected array $mismatches = [];
    protected array $fx = [];

    protected function setUp(): void
    {
        // Phải đặt trước khi app boot: tắt debugbar/trang lỗi debug để HTML ổn định
        foreach (['APP_DEBUG' => 'false', 'DEBUGBAR_ENABLED' => 'false'] as $k => $v) {
            putenv("$k=$v");
            $_ENV[$k] = $_SERVER[$k] = $v;
        }
        // Đóng băng thời gian TRƯỚC khi app boot: migration/seeder (vd bảng permission) cũng phải dùng giờ cố định,
        // nếu không golden sẽ lệch khi chạy vào ngày khác (lỗi thật đã gặp ở PoC: created_at "Thu" → "Fri").
        Carbon::setTestNow(Carbon::parse(self::FROZEN_NOW));
        parent::setUp();

        $this->seed();           // TODO(dự án): bỏ nếu seeder có dữ liệu ngẫu nhiên — dùng seedFixtures()
        $this->seedFixtures();
    }

    protected function tearDown(): void
    {
        Carbon::setTestNow();
        parent::tearDown();
    }

    /**
     * TODO(dự án): dữ liệu nghiệp vụ CỐ ĐỊNH. Không dùng factory (faker/random_int → golden không ổn định).
     * Ví dụ: $this->fx['admin'] = User::create([...]);
     */
    protected function seedFixtures(): void
    {
    }

    /** Đăng nhập bằng user cố định trước khi gọi trang cần auth. */
    protected function actingAsFixture(string $key = 'admin'): static
    {
        return $this->actingAs($this->fx[$key]);
    }

    // ---------------------------------------------------------------- snapshot helpers

    /** Chuẩn hoá phần thay đổi ngẫu nhiên giữa các lần chạy (token, hash asset...). */
    protected function normalize(string $s): string
    {
        // Ngày hôm nay THẬT: code legacy hay dùng hàm ngày thuần của PHP (date(), date_create(null)...) — Carbon::setTestNow
        // không đóng băng được → chuẩn hoá thành [TODAY] để kết quả mẫu không lệch khi chạy vào ngày khác.
        // TODO(dự án): thêm định dạng ngày mà app hiển thị nếu khác các định dạng dưới.
        foreach (['D M Y', 'Y-m-d', 'd/m/Y', 'M d, Y'] as $fmt) {
            $s = str_replace(date($fmt), '[TODAY]', $s);
        }
        $token = session()->token();
        if ($token) {
            $s = str_replace($token, '[CSRF]', $s);
        }
        $s = preg_replace('/\?id=[0-9a-f]+/', '?id=[HASH]', $s);
        $s = preg_replace('/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/', '[UUID]', $s);
        $lines = array_map('rtrim', explode("\n", str_replace("\r\n", "\n", $s)));
        return trim(preg_replace("/\n{3,}/", "\n\n", implode("\n", $lines))) . "\n";
    }

    /** Mô tả response: status, redirect, flash session; body chỉ khi không phải redirect. */
    protected function describeResponse($response, bool $withBody = true): string
    {
        $out = 'STATUS: ' . $response->getStatusCode() . "\n";
        if ($response->isRedirect()) {
            $out .= 'LOCATION: ' . $response->headers->get('Location') . "\n";
        }
        $flash = [];
        foreach (['message', 'status', 'success', 'error', 0] as $key) { // TODO(dự án): khoá flash app dùng
            if (session()->has($key)) {
                $flash[$key] = session($key);
            }
        }
        if (session()->has('errors')) {
            $flash['errors'] = session('errors')->getBag('default')->toArray();
        }
        if ($flash) {
            $out .= 'FLASH: ' . json_encode($flash, JSON_PRETTY_PRINT | JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES) . "\n";
        }
        if ($withBody && !$response->isRedirect()) {
            $type = (string) $response->headers->get('Content-Type');
            $body = (string) $response->getContent();
            if (strpos($type, 'json') !== false) {
                $body = json_encode($this->ksortRecursive(json_decode($body, true)),
                    JSON_PRETTY_PRINT | JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES);
            }
            $out .= "BODY:\n" . $body . "\n";
        }
        return $this->normalize($out);
    }

    /** Dump các bảng nghiệp vụ (bỏ cột ngẫu nhiên như password hash) để so trạng thái DB. */
    protected function dbSnapshot(): string
    {
        $dump = [];
        foreach (self::SNAPSHOT_TABLES as $table) {
            $rows = DB::table($table)->get()->map(fn ($r) => (array) $r)->all();
            foreach ($rows as &$r) {
                unset($r['password'], $r['remember_token']);
            }
            unset($r);
            usort($rows, fn ($a, $b) => strcmp(json_encode($a), json_encode($b)));
            $dump[$table] = $rows;
        }
        return json_encode($dump, JSON_PRETTY_PRINT | JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES) . "\n";
    }

    /** So với golden; gom lỗi lại thay vì dừng ngay để thấy toàn bộ khác biệt một lần. */
    protected function checkGolden(string $name, string $actual): void
    {
        $dir = __DIR__ . '/__golden__';
        $file = "$dir/$name.txt";
        $actualFile = "$dir/$name.actual.txt";
        if (!is_dir($dir)) {
            mkdir($dir, 0777, true);
        }
        if (getenv('UPDATE_GOLDEN') === '1' || !file_exists($file)) {
            file_put_contents($file, $actual);
            @unlink($actualFile);
            return;
        }
        if ($this->applyAcceptedDiffs(file_get_contents($file)) === $this->applyAcceptedDiffs($actual)) {
            @unlink($actualFile);
            return;
        }
        file_put_contents($actualFile, $actual);
        $this->mismatches[] = $name;
    }

    protected function assertNoMismatches(): void
    {
        $this->assertSame([], $this->mismatches,
            "Hành vi khác golden. So sánh: diff __golden__/<tên>.txt __golden__/<tên>.actual.txt");
    }

    private function ksortRecursive($v)
    {
        if (!is_array($v)) {
            return $v;
        }
        if (array_keys($v) !== range(0, count($v) - 1)) {
            ksort($v);
        }
        return array_map(fn ($x) => $this->ksortRecursive($x), $v);
    }
}
