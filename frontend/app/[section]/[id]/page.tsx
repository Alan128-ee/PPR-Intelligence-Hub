import { notFound } from 'next/navigation';
import { Detail } from '../../../components/Screens';
import { Admin } from '../../../components/Admin';

export default async function Page({ params }: { params: Promise<{ section: string; id: string }> }) {
  const { section, id } = await params;
  if (section === 'admin' && id === 'login') return <Admin loginOnly />;
  if (section !== 'news' && section !== 'archive') notFound();
  return <Detail section={section} id={id} />;
}
