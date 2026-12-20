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
         data-dav="<?php p($_['dav']); ?>" data-endpoint="<?php p($_['endpoint']); ?>">
        <p>В «Файлах» выберите «Поделиться» и разрешите пользователю
          <strong><?php p($_['reader']); ?></strong> только чтение со скачиванием.
          Можно также указать путь здесь. Любое устройство с доступом к DLNA сможет копировать медиа без пароля.</p>
        <div class="nc-dlna-row">
            <div>
                <label for="nc-dlna-path">Путь к файлу или папке</label>
                <input id="nc-dlna-path" type="text" autocomplete="off" placeholder="/Видео/Поход.mp4">
            </div>
            <button id="nc-dlna-add" type="button" class="primary">Открыть для DLNA</button>
        </div>
        <p>Доступ к папке распространяется на всё содержимое, включая новые файлы.
        Для выборочного показа откройте только отдельные файлы.</p>
        <h3>Общий доступ в Nextcloud</h3>
        <p id="nc-dlna-state" role="status" aria-live="polite"></p>
        <div id="nc-dlna-list"></div>
        <button id="nc-dlna-refresh" type="button">Обновить</button>
        <p>Здесь показаны прямые разрешения для служебной записи. Для показа медиа
        нужны принятие доступа и запущенная служба в домашней сети.</p>
    </div>
    <?php endif; ?>
</section>
