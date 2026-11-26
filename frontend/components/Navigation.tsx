import Link from 'next/link';

const links = [['/', 'Обзор'], ['/news', 'Новости'], ['/search', 'Поиск'], ['/digests', 'Дайджесты'], ['/archive', 'Архив'],
  ['/sources', 'Источники'], ['/competitors', 'Конкуренты'], ['/calendar', 'Календарь'], ['/admin', 'Администрирование']];

function Menu() { return links.map(([path, label]) => <Link key={path} href={path}>{label}</Link>); }

export function Navigation() {
  return <><a className="skip" href="#main">К содержанию</a><header className="site-header"><div className="shell">
    <Link className="wordmark" href="/"><span className="wordmark-symbol" aria-hidden="true"/><strong>ППР</strong><span>Intelligence Hub</span></Link><nav aria-label="Основное меню" className="wide-menu"><Menu /></nav>
    <details className="compact-menu"><summary>Меню</summary><nav aria-label="Основное меню"><Menu /></nav></details>
  </div></header></>;
}
