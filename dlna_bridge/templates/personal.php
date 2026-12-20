<?php
declare(strict_types=1);
style('dlna_bridge', 'personal');
script('dlna_bridge', 'personal');
?>
<section class="section nc-dlna-panel">
    <h2>Домашний медиасервер</h2>
    <?php if (isset($_['error'])): ?>
        <p><?php p($_['error']); ?></p>
    <?php else: ?>
    <div id="nc-dlna" data-owner="<?php p($_['owner']); ?>" data-reader="<?php p($_['reader']); ?>"
         data-fileid="<?php p($_['fileid']); ?>" data-endpoint="<?php p($_['endpoint']); ?>">
        <p>Служебная запись <strong><?php p($_['reader']); ?></strong> получит доступ на чтение
        ко всей папке и её вложениям. Устройства с доступом к DLNA смогут воспроизводить
        и копировать медиа без пароля.</p>
        <div class="nc-dlna-row">
            <div>
                <strong>Файлы / DLNA</strong>
                <p id="nc-dlna-state" role="status" aria-live="polite">Проверяем доступ…</p>
            </div>
            <button id="nc-dlna-toggle" type="button" disabled>Проверить</button>
        </div>
        <p>Здесь отображается доступ в Nextcloud. Для воспроизведения нужна запущенная служба в домашней сети.</p>
    </div>
    <?php endif; ?>
</section>
