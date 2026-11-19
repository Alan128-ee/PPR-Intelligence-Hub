import { notFound } from 'next/navigation';
import { Screen } from '../../components/Screens';
import { sections } from '../../services/routes';

export default async function Page({ params, searchParams }: {
  params: Promise<{ section: string }>; searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const { section } = await params;
  if (!Object.hasOwn(sections, section)) notFound();
  const query = await searchParams;
  return <Screen section={section} initial={Object.fromEntries(Object.entries(query).filter((entry): entry is [string, string] => typeof entry[1] === 'string'))} />;
}
