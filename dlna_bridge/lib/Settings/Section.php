<?php
declare(strict_types=1);

namespace OCA\DlnaBridge\Settings;

use OCA\DlnaBridge\AppInfo\Application;
use OCP\IURLGenerator;
use OCP\Settings\IIconSection;

final class Section implements IIconSection {
    public function __construct(private IURLGenerator $urls) {}

    public function getID(): string {
        return Application::APP_ID;
    }

    public function getName(): string {
        return 'DLNA';
    }

    public function getIcon(): string {
        return $this->urls->imagePath(Application::APP_ID, 'app.svg');
    }

    public function getPriority(): int {
        return 80;
    }
}
