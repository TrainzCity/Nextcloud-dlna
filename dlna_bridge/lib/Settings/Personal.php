<?php
declare(strict_types=1);

namespace OCA\DlnaBridge\Settings;

use OCA\DlnaBridge\AppInfo\Application;
use OCP\AppFramework\Http\TemplateResponse;
use OCP\Files\Folder;
use OCP\Files\IRootFolder;
use OCP\Files\NotFoundException;
use OCP\IAppConfig;
use OCP\IURLGenerator;
use OCP\IUserManager;
use OCP\IUserSession;
use OCP\Settings\ISettings;

final class Personal implements ISettings {
    public function __construct(
        private IAppConfig $config,
        private IUserSession $session,
        private IUserManager $users,
        private IRootFolder $root,
        private IURLGenerator $urls,
    ) {}

    private function params(): array {
        $owner = $this->config->getValueString(Application::APP_ID, 'owner');
        $uid = $this->session->getUser()?->getUID();
        if ($uid === null || $owner === '' || $uid !== $owner) {
            return ['error' => 'Для вашей учётной записи медиасервер не настроен.'];
        }
        $reader = $this->config->getValueString(Application::APP_ID, 'reader');
        if ($reader === '' || $reader === $owner || $this->users->get($reader)?->getUID() !== $reader) {
            return ['error' => 'Администратору нужно указать ID отдельной служебной записи.'];
        }
        try {
            $node = $this->root->getUserFolder($uid)->get('DLNA');
            if (!($node instanceof Folder) || $node->getOwner()?->getUID() !== $uid) {
                return ['error' => 'Папка DLNA должна принадлежать вам.'];
            }
            return [
                'owner' => $uid,
                'reader' => $reader,
                'fileid' => (string)$node->getId(),
                'endpoint' => $this->urls->getWebroot() . '/ocs/v2.php/apps/files_sharing/api/v1/shares',
            ];
        } catch (NotFoundException $e) {
            return ['error' => 'Создайте в корне раздела «Файлы» папку DLNA и обновите страницу.'];
        }
    }

    public function getForm(): TemplateResponse {
        return new TemplateResponse(Application::APP_ID, 'personal', $this->params(), '');
    }

    public function getSection(): string {
        return Application::APP_ID;
    }

    public function getPriority(): int {
        return 10;
    }
}
