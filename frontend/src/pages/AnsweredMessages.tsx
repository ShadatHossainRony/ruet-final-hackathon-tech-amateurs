import { type AnsweredMessage, MOST_ROWS, useApi, withParams } from "../api";
import { Loaded, PageTitle } from "../parts";
import { useRun } from "../session";
import { bankName, say, time } from "../words";

export function AnsweredMessages() {
  const { run, live } = useRun();
  const messages = useApi<AnsweredMessage[]>(withParams("/messages", { run: run?.id }), live, true);
  return (
    <>
      <PageTitle title="Messages without a case">
        <p className="soft">Answered questions, and messages that still wait</p>
      </PageTitle>
      <Loaded query={messages} empty="No such messages in this run.">
        {(list) => (
          <>
            {list.length === MOST_ROWS && <p className="soft">Only the newest {MOST_ROWS} messages are shown.</p>}
            <ul className="talks">
              {list.map((message) => (
                <li key={message.id} className="panel">
                  <p className="soft">
                    {message.customer_name}, {bankName(message.bank_id)}, {time(message.city_at)}
                    {message.intent && `, ${say(message.intent).text}`}
                  </p>
                  <blockquote>{message.text}</blockquote>
                  {message.reply ? (
                    <blockquote className="ours">{message.reply}</blockquote>
                  ) : (
                    <p className="badge wait">Not answered yet</p>
                  )}
                  <Sources message={message} kind="NOTICE" name={["The notice used", "The notices used"]} />
                  <Sources message={message} kind="DOCUMENT" name={["The document used", "The documents used"]} />
                </li>
              ))}
            </ul>
          </>
        )}
      </Loaded>
    </>
  );
}

function Sources({ message, kind, name: [one, several] }: {
  message: AnsweredMessage;
  kind: AnsweredMessage["sources"][number]["kind"];
  name: [one: string, several: string];
}) {
  const titles = message.sources.filter((source) => source.kind === kind).map((source) => source.title);
  if (titles.length === 0) return null;
  return (
    <p className="soft">
      {titles.length === 1 ? one : several}: {titles.join(", ")}
    </p>
  );
}
